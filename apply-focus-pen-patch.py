#!/usr/bin/env python3
"""Re-enable 1st-gen Xiaomi Focus Pen (M80p) support on latest mainline UniXNU + UniXNU-sheng.

Preserves:
- Latest SharkyWoA/NovatekTouch finger core & pure-IRQ TouchProbe architecture
- Latest ShengHidInput native macOS touch-split=1 + Virtual transport + touchMatching
- Latest ShengBattery charging thermal policy & ADC5Gen3 (battery/thermal stays higher priority than pen PMIC reads)
- Latest HidInputProbe native macOS ALS HID service
- Independent dual-boot partition targeting (applied separately by apply-dualboot-patch.py)

Requires the caller to have already restored untouched pre-PR#215 files into `device`
(package/ShengPenPower.h, package/TouchPen.h, package/TouchPenStroke.h,
 scripts/build-focus-pen.py, scripts/focus-pen.c, scripts/pen/) and checked out
`device/drivers/ShengHidInput` at 07f2c525005a2eba0b610e3b687070d6c901bea3.
"""
import argparse
import re
from pathlib import Path


def replace_exact(path: Path, old: str, new: str, label: str) -> None:
    text = path.read_text(encoding="utf-8")
    if new in text:
        print(f"[skip] {label} already applied in {path.name}")
        return
    if old not in text:
        raise SystemExit(f"[ERROR] Anchor not found for {label} in {path}")
    count = text.count(old)
    if count != 1:
        raise SystemExit(f"[ERROR] Anchor matched {count} times (expected 1) for {label} in {path}")
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text.replace(old, new, 1))
    print(f"[ok]   {label} -> {path.name}")


def patch_unixnu_core(core: Path) -> None:
    # 1. scripts/build-boot-runtime.py: restore focus_pen addon packaging & TrustCache hook
    bbr = core / "scripts/build-boot-runtime.py"
    replace_exact(
        bbr,
        (
            "        if request.get('fingerprint'):\n"
            "            addon = build_fingerprint_runtime(request, addon, work, out)\n"
        ),
        (
            "        if request.get('fingerprint'):\n"
            "            addon = build_fingerprint_runtime(request, addon, work, out)\n"
            "        if request.get('focus_pen'):\n"
            "            if request.get('target') != 'macos27' or addon is None:\n"
            "                raise ValueError('Focus Pen needs a macOS runtime addon')\n"
            "            pen = work / 'focus-pen'\n"
            "            run(sys.executable, Path(request['device']) / 'scripts/build-focus-pen.py', '--out', pen)\n"
            "            (out / 'focus-pen-service.json').write_bytes((pen / 'manifest.json').read_bytes())\n"
            "            candidate = work / 'focus-pen-addon.bin'\n"
            "            script('addon-add-dir.py', addon, candidate, 'bin', pen / 'bin',\n"
            "                   'Applications', pen / 'Applications', 'Library/LaunchDaemons', pen / 'Library/LaunchDaemons',\n"
            "                   'Library/LaunchAgents', pen / 'Library/LaunchAgents')\n"
            "            addon = out / 'focus-pen-addon.bin'\n"
            "            candidate.replace(addon)\n"
        ),
        "build-boot-runtime.py focus_pen addon builder",
    )
    replace_exact(
        bbr,
        (
            "                                  or power_bridge_report is not None\n"
            "                                  or request.get('fingerprint')):\n"
        ),
        (
            "                                  or power_bridge_report is not None\n"
            "                                  or request.get('fingerprint') or request.get('focus_pen')):\n"
        ),
        "build-boot-runtime.py focus_pen trust cache condition",
    )

    # 2. scripts/unixnu/runtime.py: ensure focus_pen triggers runtime builder
    rt = core / "scripts/unixnu/runtime.py"
    replace_exact(
        rt,
        "            spec.get('firmware_tools') or spec.get('fingerprint') or want_apple_auth):\n",
        "            spec.get('firmware_tools') or spec.get('fingerprint') or spec.get('focus_pen') or want_apple_auth):\n",
        "runtime.py focus_pen trigger",
    )

    # 3. scripts/build-sheng-source-storage.py: compile NativeHidInput.cpp & TouchProbe.cpp with -Oz
    #    to preserve __PRELINK_TEXT headroom alongside ALS/ChargingThermal/Camera/DP.
    bss = core / "scripts/build-sheng-source-storage.py"
    replace_exact(
        bss,
        "        command = build.compile_command(record, source, output, includes, flags)\n",
        (
            "        command = build.compile_command(record, source, output, includes, flags)\n"
            "        if source.name in ('NativeHidInput.cpp', 'TouchProbe.cpp') and '-Oz' not in command:\n"
            "            command.append('-Oz')\n"
        ),
        "build-sheng-source-storage.py -Oz for NativeHidInput/TouchProbe",
    )


def patch_sheng_hid_input(hid: Path) -> None:
    """Apply PR #11's native touch-split=1 + Virtual transport + touchMatching improvements
    on top of ShengHidInput @ 07f2c52500 (which carries the full Focus Pen implementation)."""
    nhi = hid / "NativeHidInput.cpp"
    for req in ("PenBlePressure.h", "PenMotion.h", "PenMotionSettings.h"):
        if not (hid / req).is_file():
            raise SystemExit(
                f"[ERROR] Missing {req} in {hid}; checkout ShengHidInput at 07f2c525005a2eba0b610e3b687070d6c901bea3 first"
            )

    replace_exact(
        nhi,
        "    bool touchOnly=false;\n    bool powerKeyOnly=false;\n",
        (
            "    bool touchOnly=false;\n"
            "    IONotifier *touchMatching=nullptr;\n"
            "    static bool touchPublished(void *target, void *, IOService *driver, IONotifier *) {\n"
            "        NativeHidInput *self=static_cast<NativeHidInput *>(target);\n"
            "        IOService *provider=driver;\n"
            "        for(unsigned depth=0;provider && depth<4;++depth) {\n"
            "            provider=provider->getProvider();\n"
            "            if(provider==self) {\n"
            "                native_hid_live_checkpoint(self);\n"
            "                break;\n"
            "            }\n"
            "        }\n"
            "        return true;\n"
            "    }\n"
            "    bool powerKeyOnly=false;\n"
        ),
        "NativeHidInput.cpp touchMatching notifier",
    )
    replace_exact(
        nhi,
        (
            "    static IOReturn touchAction(OSObject *owner,void *,void *,void *,void *) {\n"
            "        NativeHidInput *self=OSDynamicCast(NativeHidInput,owner);if(!self)return kIOReturnSuccess;\n"
            "        self->touchSend();\n"
            "        return kIOReturnSuccess;\n"
            "    }\n"
        ),
        (
            "    static IOReturn touchAction(OSObject *owner,void *,void *,void *,void *) {\n"
            "        NativeHidInput *self=OSDynamicCast(NativeHidInput,owner);if(!self)return kIOReturnSuccess;\n"
            "        self->touchSend();\n"
            "        if(self->touchOnly && self->touchRetry && self->timer)self->timer->setTimeoutMS(8);\n"
            "        return kIOReturnSuccess;\n"
            "    }\n"
        ),
        "NativeHidInput.cpp touchAction retry schedule",
    )
    replace_exact(
        nhi,
        (
            "    static void tick(OSObject *owner,IOTimerEventSource *source) {\n"
            "        NativeHidInput *self=OSDynamicCast(NativeHidInput,owner);if(!self)return;\n"
            "        native_hid_live_checkpoint(self);\n"
            "        if(self->touchRetry)self->touchSend();\n"
            "        if(self->touchOnly){source->setTimeoutMS(1000);return;}\n"
        ),
        (
            "    static void tick(OSObject *owner,IOTimerEventSource *source) {\n"
            "        NativeHidInput *self=OSDynamicCast(NativeHidInput,owner);if(!self)return;\n"
            "        if(self->touchRetry)self->touchSend();\n"
            "        if(self->touchOnly) {\n"
            "            if(self->touchRetry)source->setTimeoutMS(1000);\n"
            "            return;\n"
            "        }\n"
            "        native_hid_live_checkpoint(self);\n"
        ),
        "NativeHidInput.cpp tick touchOnly fast path",
    )
    replace_exact(
        nhi,
        "        return OSString::withCString(touchOnly?\"SPI\":\"Virtual\");\n",
        "        return OSString::withCString(\"Virtual\");\n",
        "NativeHidInput.cpp touchOnly Virtual transport",
    )
    replace_exact(
        nhi,
        (
            "        unsigned touch=0;\n"
            "        touchEnabled=PE_parse_boot_argn(\"touch-hid\",&touch,sizeof(touch)) && touch==1;\n"
        ),
        (
            "        unsigned touch=0, split=0;\n"
            "#if defined(XNU_TARGET_OS_OSX) && XNU_TARGET_OS_OSX\n"
            "        split=1;\n"
            "#endif\n"
            "        PE_parse_boot_argn(\"touch-split\",&split,sizeof(split));\n"
            "        touchEnabled=!touchOnly && split!=1 && PE_parse_boot_argn(\"touch-hid\",&touch,sizeof(touch)) && touch==1;\n"
        ),
        "NativeHidInput.cpp touch-split=1 default on macOS",
    )
    replace_exact(
        nhi,
        "        if(touchOnly||touchEnabled){setProperty(\"Built-In\",true);setProperty(\"DisplayIntegrated\",true);setProperty(\"DigitizerCollectionDispatch\",true);}\n",
        (
            "        if(touchOnly) {\n"
            "            setProperty(\"PrimaryUsagePage\",(unsigned long long)0x0d,32);\n"
            "            setProperty(\"PrimaryUsage\",(unsigned long long)0x04,32);\n"
            "        }\n"
            "        if(touchOnly||touchEnabled){setProperty(\"Built-In\",true);setProperty(\"DisplayIntegrated\",true);setProperty(\"DigitizerCollectionDispatch\",true);}\n"
        ),
        "NativeHidInput.cpp touchOnly PrimaryUsagePage/Usage",
    )
    replace_exact(
        nhi,
        (
            "        if(!timer || inputLoop->addEventSource(timer)!=kIOReturnSuccess) {\n"
            "            OSSafeReleaseNULL(timer);IOHIDDevice::stop(provider);return false;\n"
            "        }\n"
            "        if(touchOnly||touchEnabled) {\n"
        ),
        (
            "        if(!timer || inputLoop->addEventSource(timer)!=kIOReturnSuccess) {\n"
            "            OSSafeReleaseNULL(timer);IOHIDDevice::stop(provider);return false;\n"
            "        }\n"
            "        if(touchOnly) {\n"
            "            OSDictionary *matching=IOService::serviceMatching(\"IOHIDEventDriver\");\n"
            "            if(matching)touchMatching=IOService::addMatchingNotification(\n"
            "                gIOFirstPublishNotification,matching,touchPublished,this);\n"
            "            if(!touchMatching)native_hid_live_checkpoint(this);\n"
            "        }\n"
            "        if(touchOnly||touchEnabled) {\n"
        ),
        "NativeHidInput.cpp touchOnly addMatchingNotification",
    )
    replace_exact(
        nhi,
        "        timer->setTimeoutMS(1000);return true;\n",
        "        if(!touchOnly)timer->setTimeoutMS(1000);\n        return true;\n",
        "NativeHidInput.cpp skip idle timer on touchOnly",
    )
    replace_exact(
        nhi,
        "        if((touchOnly||touchEnabled) && &native_touch_set_sink)native_touch_set_sink(nullptr,nullptr);\n",
        (
            "        if(touchMatching){touchMatching->remove();touchMatching=nullptr;}\n"
            "        if((touchOnly||touchEnabled) && &native_touch_set_sink)native_touch_set_sink(nullptr,nullptr);\n"
        ),
        "NativeHidInput.cpp cleanup touchMatching on stop",
    )


def patch_sheng_novatek_touch(novatek: Path) -> None:
    """Keep SharkyWoA finger core intact, but defer cmd 0x04=0x00 to TouchProbe.cpp::syncModes()
    so touch-pen=1 can enable 0x7b stylus scanning without fighting cmd 0x04=0x00."""
    proto = novatek / "NvtProtocol.c"
    replace_exact(
        proto,
        "    if ((r=nvt_set_custom_cmd(c,0x04,0x00))) return r;   // keep controller in finger THP matrix scan mode\n",
        "    // cmd 0x04=0x00 (finger-only) vs 0x7b (pen switch) is selected by TouchProbe.cpp::syncModes().\n",
        "NvtProtocol.c defer cmd 0x04 to TouchProbe",
    )


def patch_sheng_device(device: Path) -> None:
    # Verify restored pre-PR#215 files exist
    for rel in (
        "package/ShengPenPower.h",
        "package/TouchPen.h",
        "package/TouchPenStroke.h",
        "scripts/build-focus-pen.py",
        "scripts/focus-pen.c",
        "scripts/pen/xiaomi-pen-status.m",
    ):
        if not (device / rel).is_file():
            raise SystemExit(
                f"[ERROR] Missing restored file {rel} in {device}; checkout it from UniXNU-sheng 6631a6b9ad first"
            )

    # 1. scripts/build-gop-legacy-display-27.py
    bgld = device / "scripts/build-gop-legacy-display-27.py"
    replace_exact(
        bgld,
        "            'ShengBattery.cpp', 'ShengBattmgr.c', 'ShengBattmgr.h', 'ShengAdc5Gen3.h', 'ShengChargeThermal.h',\n",
        (
            "            'ShengBattery.cpp', 'ShengBattmgr.c', 'ShengBattmgr.h', 'ShengAdc5Gen3.h', 'ShengChargeThermal.h',\n"
            "            'ShengPenPower.h', 'TouchPen.h', 'TouchPenStroke.h',\n"
        ),
        "build-gop-legacy-display-27.py register pen headers",
    )
    replace_exact(
        bgld,
        "compile_cpp(hid_probe, OUT / 'HidInputProbe.o')\n",
        "compile_cpp(hid_probe, OUT / 'HidInputProbe.o', ('-Oz',))\n",
        "build-gop-legacy-display-27.py -Oz for HidInputProbe",
    )

    # 2. package/HidInputProbe.cpp
    hip = device / "package/HidInputProbe.cpp"
    replace_exact(
        hip,
        "extern \"C\" IOService *native_hid_power_key_allocate(void) __attribute__((weak_import));\n",
        (
            "extern \"C\" IOService *native_hid_power_key_allocate(void) __attribute__((weak_import));\n"
            "#if defined(XNU_TARGET_OS_OSX) && XNU_TARGET_OS_OSX\n"
            "extern \"C\" IOService *native_hid_pen_allocate(void);\n"
            "extern \"C\" IOService *native_hid_pen_pointer_allocate(void);\n"
            "#endif\n"
        ),
        "HidInputProbe.cpp pen allocator declarations",
    )
    replace_exact(
        hip,
        (
            "                    if(started && split!=1) {\n"
            "                        thread_t guard=nullptr;\n"
            "                        if(kernel_thread_start(digitizerPairGuard,device,&guard)==KERN_SUCCESS)thread_deallocate(guard);\n"
            "                    }\n"
        ),
        (
            "                    if(started && split!=1) {\n"
            "                        thread_t guard=nullptr;\n"
            "                        if(kernel_thread_start(digitizerPairGuard,device,&guard)==KERN_SUCCESS)thread_deallocate(guard);\n"
            "                    }\n"
            "#if defined(XNU_TARGET_OS_OSX) && XNU_TARGET_OS_OSX\n"
            "                    unsigned pen = 0;\n"
            "                    if (started && PE_parse_boot_argn(\"touch-pen\", &pen, sizeof pen) && pen == 1) {\n"
            "                        IOService *pointer=native_hid_pen_pointer_allocate();\n"
            "                        const bool pointerAttached=pointer && pointer->init() && pointer->attach(resource);\n"
            "                        if(!pointerAttached || !pointer->start(resource)) {\n"
            "                            if(pointerAttached)pointer->detach(resource);\n"
            "                            OSSafeReleaseNULL(pointer);\n"
            "                        }\n"
            "                        IOService *devicePen = native_hid_pen_allocate();\n"
            "                        const bool attachedPen = devicePen && devicePen->init() && devicePen->attach(resource);\n"
            "                        if (!attachedPen || !devicePen->start(resource)) {\n"
            "                            if (attachedPen) devicePen->detach(resource);\n"
            "                            OSSafeReleaseNULL(devicePen);\n"
            "                        }\n"
            "                    }\n"
            "#endif\n"
        ),
        "HidInputProbe.cpp start pen + pointer HID services",
    )

    # 3. package/BootDiagExport.c
    bde = device / "package/BootDiagExport.c"
    replace_exact(
        bde,
        "SYSCTL_DECL(_kern);\n",
        (
            "SYSCTL_DECL(_kern);\n"
            "#if defined(XNU_TARGET_OS_OSX) && XNU_TARGET_OS_OSX\n"
            "extern void sheng_pen_update(unsigned, unsigned);\n"
            "extern unsigned native_hid_pen_options(unsigned, bool);\n"
            "extern bool native_hid_pen_options_valid(unsigned);\n"
            "extern void native_hid_pen_keymap_ready(unsigned);\n"
            "extern void native_hid_pen_ble_telemetry(uint64_t out[6]) __attribute__((weak_import));\n"
            "extern void native_hid_pen_ble_last_id(uint32_t *vid, uint32_t *pid) __attribute__((weak_import));\n"
            "extern volatile uint32_t native_pen_thp_diag[8] __attribute__((weak_import));\n"
            "static int unixnu_pen_motion SYSCTL_HANDLER_ARGS {\n"
            "#pragma unused(oidp, arg1, arg2)\n"
            "  unsigned enabled=0;\n"
            "  if(!PE_parse_boot_argn(\"touch-pen\",&enabled,sizeof enabled) || enabled!=1)return ENOTSUP;\n"
            "  int value=(int)native_hid_pen_options(0,false);\n"
            "  const int result=sysctl_handle_int(oidp,&value,0,req);\n"
            "  if(result || !req->newptr)return result;\n"
            "  if(value<0 || !native_hid_pen_options_valid((unsigned)value))return EINVAL;\n"
            "  native_hid_pen_options((unsigned)value,true);\n"
            "  return 0;\n"
            "}\n"
            "static const char d_pen_motion[] BDE_DC = \"Focus Pen scroll percent and stabilization level\";\n"
            "SYSCTL_PROC(_kern, OID_AUTO, unixnu_pen_motion, CTLTYPE_INT | CTLFLAG_RW | CTLFLAG_ANYBODY | CTLFLAG_LOCKED,\n"
            "            NULL, 0, unixnu_pen_motion, \"I\", d_pen_motion);\n\n"
            "static int unixnu_pen_ble_state SYSCTL_HANDLER_ARGS {\n"
            "#pragma unused(oidp, arg1, arg2)\n"
            "  unsigned enabled = 0;\n"
            "  if (!PE_parse_boot_argn(\"touch-pen\", &enabled, sizeof enabled) || enabled != 1) return ENOTSUP;\n"
            "  uint64_t state[6] = {1, 0, 0, 0, 0, 0};\n"
            "  if (&native_hid_pen_ble_telemetry) native_hid_pen_ble_telemetry(state);\n"
            "  return SYSCTL_OUT(req, state, sizeof state);\n"
            "}\n"
            "static const char d_pen_ble[] BDE_DC = \"Read-only Focus Pen kernel BLE pressure and barrel telemetry\";\n"
            "SYSCTL_PROC(_kern, OID_AUTO, unixnu_pen_ble_state, CTLTYPE_OPAQUE | CTLFLAG_RD | CTLFLAG_LOCKED,\n"
            "            NULL, 0, unixnu_pen_ble_state, \"S\", d_pen_ble);\n\n"
            "static int unixnu_pen_input SYSCTL_HANDLER_ARGS {\n"
            "#pragma unused(oidp, arg1, arg2)\n"
            "  unsigned enabled = 0;\n"
            "  if (!PE_parse_boot_argn(\"touch-pen\", &enabled, sizeof enabled) || enabled != 1) return ENOTSUP;\n"
            "  if (!req->newptr || req->newlen != 2 * sizeof(uint32_t)) return EINVAL;\n"
            "  uint32_t sample[2];\n"
            "  const int result = SYSCTL_IN(req, sample, sizeof sample);\n"
            "  if (result) return result;\n"
            "  if(sample[0]>2)return EINVAL;\n"
            "  if(sample[0]==2) {\n"
            "    if(sample[1] && !native_hid_pen_options_valid(sample[1]))return EINVAL;\n"
            "    native_hid_pen_keymap_ready(sample[1]);return 0;\n"
            "  }\n"
            "  if(sample[1]>(sample[0]==0?8191u:7u))return EINVAL;\n"
            "  sheng_pen_update(sample[0], sample[1]);\n"
            "  return 0;\n"
            "}\n"
            "static const char d_pen_input[] BDE_DC = \"Local Focus Pen pressure and barrel state\";\n"
            "SYSCTL_PROC(_kern, OID_AUTO, unixnu_pen_input, CTLTYPE_OPAQUE | CTLFLAG_WR | CTLFLAG_LOCKED,\n"
            "            NULL, 0, unixnu_pen_input, \"S\", d_pen_input);\n"
            "#endif\n"
        ),
        "BootDiagExport.c pen sysctls",
    )
    replace_exact(
        bde,
        (
            "    DD_PUT(f_touch, native_touch_stage_done, &native_touch_frames ? native_touch_frames : 0u,\n"
            "           &native_touch_error ? native_touch_error : 0, i0, i1, i2, w0, w1, w2, w3, w4, w5);\n"
            "  }\n"
            "#pragma clang diagnostic pop\n"
        ),
        (
            "    DD_PUT(f_touch, native_touch_stage_done, &native_touch_frames ? native_touch_frames : 0u,\n"
            "           &native_touch_error ? native_touch_error : 0, i0, i1, i2, w0, w1, w2, w3, w4, w5);\n"
            "  }\n"
            "#if defined(XNU_TARGET_OS_OSX) && XNU_TARGET_OS_OSX\n"
            "  if (&native_pen_thp_diag) {\n"
            "    uint32_t bvid = 0, bpid = 0;\n"
            "    if (&native_hid_pen_ble_last_id) native_hid_pen_ble_last_id(&bvid, &bpid);\n"
            "    static const char f_pen[] BL_DC_STR =\n"
            "      \"[pen] 0x1d=%u dec=%u other=%u last_other=0x%x mode=0x%x xy=%u,%u p=%u ble=%x:%x\\n\";\n"
            "    DD_PUT(f_pen, native_pen_thp_diag[0], native_pen_thp_diag[1], native_pen_thp_diag[2],\n"
            "           native_pen_thp_diag[3], native_pen_thp_diag[4], native_pen_thp_diag[5],\n"
            "           native_pen_thp_diag[6], native_pen_thp_diag[7], bvid, bpid);\n"
            "  }\n"
            "#endif\n"
            "#pragma clang diagnostic pop\n"
        ),
        "BootDiagExport.c pen telemetry line in unixnu_disp_diag",
    )

    # 4. package/ShengBattery.cpp (keep charging thermal policy highest priority, pen PMIC reads lowest)
    bat = device / "package/ShengBattery.cpp"
    replace_exact(
        bat,
        "#include \"ShengChargeThermal.h\"\n",
        "#include \"ShengChargeThermal.h\"\n#include \"ShengPenPower.h\"\n",
        "ShengBattery.cpp include ShengPenPower.h",
    )
    replace_exact(
        bat,
        "    ShengChargeAuth auth;\n    bool chargeAuthEnabled = true;\n",
        (
            "    ShengChargeAuth auth;\n"
            "    ShengPenPower penPower;\n"
            "    IOTimerEventSource *penTimer = nullptr;\n"
            "    bool penEnabled = false;\n"
            "    bool penDockKnown = false, penDocked = false;\n"
            "    bool chargeAuthEnabled = true;\n"
        ),
        "ShengBattery.cpp pen state members",
    )
    replace_exact(
        bat,
        (
            "        if (auth.pending || bm.in_flight || bm.limit_in_flight || bm.keyboard_in_flight >= 0 ||\n"
            "            bm.suspend_in_flight >= 0 || bm.thermal_in_flight >= 0 || bm.fcc_in_flight != 0u) return;\n"
        ),
        (
            "        if (auth.pending || bm.in_flight || bm.limit_in_flight || bm.keyboard_in_flight >= 0 ||\n"
            "            bm.suspend_in_flight >= 0 || bm.thermal_in_flight >= 0 || bm.fcc_in_flight != 0u || penPower.in_flight) return;\n"
        ),
        "ShengBattery.cpp pump busy check",
    )
    replace_exact(
        bat,
        (
            "        if (!n) {\n"
            "            const uint32_t delay = sheng_charge_auth_wait_ms(&auth, chargeNowMs());\n"
            "            if (delay) authTimer->setTimeoutMS(delay);\n"
            "        }\n"
            "        if (!n) return;\n"
            "        if (sheng_adsp_send(channel, out, n)) native_battery_stats[15] = native_battery_stats[15] + 1;  // the timer skips the field\n"
            "        request->setTimeoutMS(kRequestMs);\n"
            "    }\n"
        ),
        (
            "        if (!n) {\n"
            "            const uint32_t delay = sheng_charge_auth_wait_ms(&auth, chargeNowMs());\n"
            "            if (delay) authTimer->setTimeoutMS(delay);\n"
            "            if (penEnabled) n = pen_power_next(&penPower, out);\n"
            "        }\n"
            "        if (!n) return;\n"
            "        if (sheng_adsp_send(channel, out, n)) native_battery_stats[15] = native_battery_stats[15] + 1;  // the timer skips the field\n"
            "        request->setTimeoutMS(penPower.in_flight ? 500 : kRequestMs);\n"
            "    }\n"
            "    void publishPen() {\n"
            "        static const char *keys[PenPowerFields] = {\"PenMacLow\", \"PenMacHigh\", \"TxIout\", \"TxVout\", \"Soc\",\n"
            "            \"Hall3\", \"Hall4\", \"TxState\", \"PlaceError\"};\n"
            "        OSDictionary *snapshot = OSDictionary::withCapacity(15);\n"
            "        if (!snapshot) return;\n"
            "        const auto put = [&](const char *key, uint64_t value) {\n"
            "            OSNumber *n = OSNumber::withNumber(value, 64);\n"
            "            if (n) {snapshot->setObject(key, n); n->release();}\n"
            "        };\n"
            "        put(\"Version\", 1); put(\"Sequence\", penPower.sequence); put(\"SampleTimeMs\", penPower.sampled_ms);\n"
            "        put(\"ValidMask\", penPower.valid); put(\"Errors\", penPower.errors);\n"
            "        put(\"LastResult\", (uint32_t)penPower.last_result);\n"
            "        for (unsigned i = 0; i < PenPowerFields; ++i) put(keys[i], penPower.value[i]);\n"
            "        setProperty(\"ShengPenState\", snapshot); snapshot->release();\n"
            "        const unsigned hallMask=(1u<<PenHall3)|(1u<<PenHall4);\n"
            "        if((penPower.valid&hallMask)==hallMask && penPower.value[PenHall3]<=1 && penPower.value[PenHall4]<=1) {\n"
            "            const bool docked=penPower.value[PenHall3]==0 || penPower.value[PenHall4]==0;\n"
            "            const bool changed=penDockKnown && docked!=penDocked;\n"
            "            penDockKnown=true;penDocked=docked;\n"
            "            if(changed)messageClients(kIOMessageServicePropertyChange);\n"
            "        }\n"
            "    }\n"
            "    static void penTick(OSObject *owner, IOTimerEventSource *sender) {\n"
            "        ShengBattery *self = OSDynamicCast(ShengBattery, owner);\n"
            "        if (!self || !self->penEnabled) return;\n"
            "        const uint64_t now = chargeNowMs();\n"
            "        if (self->wasUp) {\n"
            "            if (self->penPower.active && now - self->penPower.started_ms > 5000) {\n"
            "                if (self->penPower.in_flight) self->request->cancelTimeout();\n"
            "                pen_power_invalidate(&self->penPower); self->publishPen();\n"
            "            }\n"
            "            pen_power_begin(&self->penPower, now); self->pump();\n"
            "        }\n"
            "        sender->setTimeoutMS(1000);\n"
            "    }\n"
        ),
        "ShengBattery.cpp pump pen dispatch, publishPen and penTick",
    )
    replace_exact(
        bat,
        (
            "                self->cableKnown = self->usbDisconnected = false;\n"
            "                self->bm.sdp_limit_ua = self->sdpLimit;\n"
            "                self->wasUp = false;\n"
            "            }\n"
        ),
        (
            "                self->cableKnown = self->usbDisconnected = false;\n"
            "                self->bm.sdp_limit_ua = self->sdpLimit;\n"
            "                self->wasUp = false;\n"
            "                pen_power_invalidate(&self->penPower); if (self->penEnabled) self->publishPen();\n"
            "            }\n"
        ),
        "ShengBattery.cpp invalidate pen on channelLost",
    )
    replace_exact(
        bat,
        (
            "                sheng_battmgr_refresh(&self->bm, 1);\n"
            "                self->pump();\n"
            "                self->refresh->setTimeoutMS(kRefreshMs);\n"
            "            }\n"
        ),
        (
            "                sheng_battmgr_refresh(&self->bm, 1);\n"
            "                self->pump();\n"
            "                self->refresh->setTimeoutMS(kRefreshMs);\n"
            "                if (self->penEnabled) self->penTimer->setTimeoutMS(1000);\n"
            "            }\n"
        ),
        "ShengBattery.cpp arm penTimer on DSP up",
    )
    replace_exact(
        bat,
        (
            "                sheng_charge_auth_init(&self->auth, self->chargeAuthEnabled ? &kChargeCrypto : nullptr);\n"
            "                self->cableKnown = self->usbDisconnected = false;\n"
            "            }\n"
            "        }\n"
        ),
        (
            "                sheng_charge_auth_init(&self->auth, self->chargeAuthEnabled ? &kChargeCrypto : nullptr);\n"
            "                self->cableKnown = self->usbDisconnected = false;\n"
            "                pen_power_invalidate(&self->penPower); if (self->penEnabled) self->publishPen();\n"
            "            }\n"
            "        }\n"
        ),
        "ShengBattery.cpp invalidate pen on DSP down",
    )
    replace_exact(
        bat,
        "            if (sheng_charge_auth_receive(&self->auth, data, length, chargeNowMs())) {\n",
        (
            "            const int penResult = pen_power_receive(&self->penPower, data, length, chargeNowMs());\n"
            "            if (penResult) {\n"
            "                self->request->cancelTimeout();\n"
            "                if (penResult == 2) self->publishPen();\n"
            "                self->pump(); continue;\n"
            "            }\n"
            "            if (sheng_charge_auth_receive(&self->auth, data, length, chargeNowMs())) {\n"
        ),
        "ShengBattery.cpp handle pen_power_receive",
    )
    replace_exact(
        bat,
        (
            "        if (!self || !self->wasUp) return;\n"
            "        if (self->auth.pending) {\n"
        ),
        (
            "        if (!self || !self->wasUp) return;\n"
            "        if (self->penPower.in_flight) {\n"
            "            if (pen_power_timeout(&self->penPower, chargeNowMs()) == 2) self->publishPen();\n"
            "            self->pump(); return;\n"
            "        }\n"
            "        if (self->auth.pending) {\n"
        ),
        "ShengBattery.cpp handle pen_power_timeout",
    )
    replace_exact(
        bat,
        (
            "        sheng_battmgr_init(&bm);\n"
            "        sheng_battmgr_ac_debounce_init(&acDebounce);\n"
            "        sheng_ct_init(&chargeThermal);\n"
        ),
        (
            "        sheng_battmgr_init(&bm);\n"
            "        sheng_battmgr_ac_debounce_init(&acDebounce);\n"
            "        sheng_ct_init(&chargeThermal);\n"
            "        pen_power_init(&penPower);\n"
            "        uint32_t pen = 0;\n"
            "        penEnabled = PE_parse_boot_argn(\"touch-pen\", &pen, sizeof pen) && pen == 1;\n"
        ),
        "ShengBattery.cpp init penPower & parse touch-pen",
    )
    replace_exact(
        bat,
        (
            "        chargeThermalTimer = IOTimerEventSource::timerEventSource(this, &ShengBattery::chargeThermalAction);\n"
            "        if (!loop || !ringLock || !inbox || !request || !refresh || !ucsiTimer || !authTimer ||\n"
            "            !acDebounceTimer || !chargeThermalTimer ||\n"
            "            loop->addEventSource(inbox) != kIOReturnSuccess ||\n"
            "            loop->addEventSource(request) != kIOReturnSuccess || loop->addEventSource(refresh) != kIOReturnSuccess ||\n"
            "            loop->addEventSource(ucsiTimer) != kIOReturnSuccess || loop->addEventSource(authTimer) != kIOReturnSuccess ||\n"
            "            loop->addEventSource(acDebounceTimer) != kIOReturnSuccess ||\n"
            "            loop->addEventSource(chargeThermalTimer) != kIOReturnSuccess)\n"
            "            return false;\n"
        ),
        (
            "        chargeThermalTimer = IOTimerEventSource::timerEventSource(this, &ShengBattery::chargeThermalAction);\n"
            "        if (penEnabled) penTimer = IOTimerEventSource::timerEventSource(this, &ShengBattery::penTick);\n"
            "        if (!loop || !ringLock || !inbox || !request || !refresh || !ucsiTimer || !authTimer ||\n"
            "            !acDebounceTimer || !chargeThermalTimer ||\n"
            "            loop->addEventSource(inbox) != kIOReturnSuccess ||\n"
            "            loop->addEventSource(request) != kIOReturnSuccess || loop->addEventSource(refresh) != kIOReturnSuccess ||\n"
            "            loop->addEventSource(ucsiTimer) != kIOReturnSuccess || loop->addEventSource(authTimer) != kIOReturnSuccess ||\n"
            "            loop->addEventSource(acDebounceTimer) != kIOReturnSuccess ||\n"
            "            loop->addEventSource(chargeThermalTimer) != kIOReturnSuccess)\n"
            "            return false;\n"
            "        if (penEnabled && (!penTimer || loop->addEventSource(penTimer) != kIOReturnSuccess)) return false;\n"
        ),
        "ShengBattery.cpp allocate & attach penTimer",
    )

    # 5. package/TouchProbe.cpp (preserve latest pure-IRQ + SharkyWoA finger core, add M80p 0x1d stylus path)
    tp = device / "package/TouchProbe.cpp"
    replace_exact(
        tp,
        (
            "#if defined(XNU_TARGET_OS_OSX) && XNU_TARGET_OS_OSX\n"
            "#include <IOKit/pwr_mgt/RootDomain.h>\n"
            "#endif\n"
        ),
        (
            "#if defined(XNU_TARGET_OS_OSX) && XNU_TARGET_OS_OSX\n"
            "#include <IOKit/pwr_mgt/RootDomain.h>\n"
            "#include \"TouchPen.h\"\n"
            "#include \"TouchPenStroke.h\"\n\n"
            "extern \"C\" bool native_hid_pen_report(int, int, unsigned, unsigned, int, int);\n"
            "extern \"C\" bool native_hid_pen_ble_sample(uint32_t *, uint64_t *, uint32_t *) __attribute__((weak_import));\n"
            "extern \"C\" { volatile uint32_t native_pen_thp_diag[8]; }\n"
            "static uint64_t penPressureTime;\n"
            "static unsigned penPressure, penButtons;\n\n"
            "static inline uint64_t penTicksToNs(uint64_t ticks)\n"
            "{\n"
            "    uint64_t ns = 0;\n"
            "    if (ticks) absolutetime_to_nanoseconds(ticks, &ns);\n"
            "    return ns;\n"
            "}\n\n"
            "extern \"C\" void sheng_pen_update(unsigned kind, unsigned value)\n"
            "{\n"
            "    if (kind == 0) {\n"
            "        __atomic_store_n(&penPressure, value, __ATOMIC_RELAXED);\n"
            "        __atomic_store_n(&penPressureTime, mach_absolute_time(), __ATOMIC_RELEASE);\n"
            "    } else {\n"
            "        __atomic_store_n(&penButtons, value, __ATOMIC_RELEASE);\n"
            "    }\n"
            "}\n"
            "#endif\n"
        ),
        "TouchProbe.cpp pen headers & BLE pressure bridge",
    )
    replace_exact(
        tp,
        (
            "        constexpr bool highResponse = true;\n"
            "#else\n"
            "        constexpr bool highResponse = false;\n"
            "#endif\n"
        ),
        (
            "        constexpr bool highResponse = true;\n"
            "        unsigned penRequested = 0;\n"
            "        PE_parse_boot_argn(\"touch-pen\", &penRequested, sizeof penRequested);\n"
            "        const bool penEnabled = penRequested == 1;\n"
            "        unsigned penModel = 1;\n"
            "        PE_parse_boot_argn(\"touch-pen-model\", &penModel, sizeof penModel);\n"
            "        const auto enablePenController = [&]() {\n"
            "            if (!penEnabled) return;\n"
            "            const uint8_t command[] = {0x7b, static_cast<uint8_t>(penModel & 0xffu)};\n"
            "            const uint32_t addr = s->chip.map->event_buf + NVT_EVENT_HOST_CMD;\n"
            "            uint8_t status = 0xff;\n"
            "            int result = NVT_ERR_TIMEOUT;\n"
            "            for (unsigned attempt = 0; attempt != 3; ++attempt) {\n"
            "                if (nvt_write(&s->chip, addr, command, sizeof command)) break;\n"
            "                IOSleep(11);\n"
            "                if (nvt_read(&s->chip, addr, &status, 1)) break;\n"
            "                if (status == 0) { result = 0; break; }\n"
            "            }\n"
            "            native_pen_thp_diag[4] = ((penModel & 0xffu) << 16) | ((static_cast<uint32_t>(result) & 0xffu) << 8) | status;\n"
            "            IOLog(\"[sheng-pen] controller mode=%u rc=%d ack=%u\\n\", penModel, result, status);\n"
            "        };\n"
            "        bool penStream = false;\n"
            "        penStroke::StrokeState penStrokeState = {};\n"
            "        uint64_t lastPenPollNs = 0;\n"
            "        const auto samplePenBle = [&](uint32_t &outPressure, uint64_t &outTimeNs,\n"
            "                                      uint32_t &outButtons, bool &outConnected) {\n"
            "            uint32_t blePressure = 0, bleButtons = 0;\n"
            "            uint64_t bleTime = 0;\n"
            "            const bool kernelBle = &native_hid_pen_ble_sample &&\n"
            "                native_hid_pen_ble_sample(&blePressure, &bleTime, &bleButtons);\n"
            "            const uint64_t pressureTime = kernelBle ? bleTime :\n"
            "                __atomic_load_n(&penPressureTime, __ATOMIC_ACQUIRE);\n"
            "            outPressure = kernelBle ? blePressure :\n"
            "                __atomic_load_n(&penPressure, __ATOMIC_RELAXED);\n"
            "            outButtons = kernelBle ? bleButtons :\n"
            "                __atomic_load_n(&penButtons, __ATOMIC_ACQUIRE);\n"
            "            outTimeNs = penTicksToNs(pressureTime);\n"
            "            outConnected = kernelBle || (pressureTime != 0);\n"
            "        };\n"
            "        const auto emitPenOutput = [&](const penStroke::Output &out, uint32_t buttons, bool wasInRange) {\n"
            "            if (out.action == penStroke::Action::ReleaseRange) {\n"
            "                native_hid_pen_report(out.x, out.y, 0, 0, 0, 0);\n"
            "                native_pen_thp_diag[7] = 0;\n"
            "            } else if (out.action == penStroke::Action::Emit) {\n"
            "                const unsigned flags = (out.inRange ? shengPen::inRange : 0u) |\n"
            "                    (out.tipDown ? shengPen::tip : 0u) | (buttons << 2);\n"
            "                native_pen_thp_diag[1] = native_pen_thp_diag[1] + 1;\n"
            "                native_pen_thp_diag[5] = static_cast<uint32_t>(out.x);\n"
            "                native_pen_thp_diag[6] = static_cast<uint32_t>(out.y);\n"
            "                native_pen_thp_diag[7] = static_cast<uint32_t>(out.pressure);\n"
            "                const bool sent = native_hid_pen_report(out.x, out.y, out.pressure, flags, out.tx, out.ty);\n"
            "                if (sent) touchTickleUserActivity();\n"
            "                if (!sent && !wasInRange) penStrokeState.inRange = false;\n"
            "            }\n"
            "        };\n"
            "        const auto releasePen = [&] {\n"
            "            const auto out = penStrokeState.releaseRange();\n"
            "            if (out.action == penStroke::Action::ReleaseRange) {\n"
            "                native_hid_pen_report(out.x, out.y, 0, 0, 0, 0);\n"
            "                native_pen_thp_diag[7] = 0;\n"
            "            }\n"
            "        };\n"
            "        int lastFingerCount = 0;\n"
            "        unsigned emptyFingerFrames = 0;\n"
            "        bool suppressFingerBurst = false;\n"
            "#else\n"
            "        constexpr bool highResponse = false;\n"
            "        constexpr bool penEnabled = false;\n"
            "#endif\n"
        ),
        "TouchProbe.cpp pen state & helper lambdas",
    )
    replace_exact(
        tp,
        (
            "            if (!fingerModeConfirmed) {\n"
            "                const int rc = nvt_set_custom_cmd(&s->chip, 0x04, 0x00);\n"
            "                appliedCharger = appliedResponse = -1;\n"
            "                if (rc) return rc;\n"
            "                fingerModeConfirmed = true;\n"
            "            }\n"
        ),
        (
            "            if (!fingerModeConfirmed) {\n"
            "                appliedCharger = appliedResponse = -1;\n"
            "                if (penEnabled) {\n"
            "#if defined(XNU_TARGET_OS_OSX) && XNU_TARGET_OS_OSX\n"
            "                    enablePenController();\n"
            "#endif\n"
            "                    fingerModeConfirmed = true;\n"
            "                } else {\n"
            "                    const int rc = nvt_set_custom_cmd(&s->chip, 0x04, 0x00);\n"
            "                    if (rc) return rc;\n"
            "                    fingerModeConfirmed = true;\n"
            "                }\n"
            "            }\n"
        ),
        "TouchProbe.cpp syncModes pen 0x7b vs finger 0x04",
    )
    replace_exact(
        tp,
        (
            "        const auto restoreScan = [&](bool reload) {\n"
            "            if (hadContacts) {\n"
            "                publish(0, kNoContacts);\n"
            "                hadContacts = false;\n"
            "                native_touch_contacts = 0;\n"
            "            }\n"
        ),
        (
            "        const auto restoreScan = [&](bool reload) {\n"
            "#if defined(XNU_TARGET_OS_OSX) && XNU_TARGET_OS_OSX\n"
            "            if (penStrokeState.inRange) releasePen();\n"
            "            penStream = false;\n"
            "#endif\n"
            "            if (hadContacts) {\n"
            "                publish(0, kNoContacts);\n"
            "                hadContacts = false;\n"
            "                native_touch_contacts = 0;\n"
            "            }\n"
        ),
        "TouchProbe.cpp releasePen on restoreScan",
    )
    replace_exact(
        tp,
        (
            "            if (!__atomic_load_n(&gTouchWork, __ATOMIC_ACQUIRE)) {\n"
            "                assert_wait((event_t)&gTouchWork, THREAD_UNINT);\n"
            "                if (__atomic_load_n(&gTouchWork, __ATOMIC_ACQUIRE))\n"
            "                    clear_wait(current_thread(), THREAD_AWAKENED);\n"
            "                else thread_block(THREAD_CONTINUE_NULL);\n"
            "            }\n"
        ),
        (
            "            if (!__atomic_load_n(&gTouchWork, __ATOMIC_ACQUIRE)) {\n"
            "#if defined(XNU_TARGET_OS_OSX) && XNU_TARGET_OS_OSX\n"
            "                if (penStrokeState.inRange) {\n"
            "                    const uint64_t nowTicks = mach_absolute_time();\n"
            "                    const uint64_t waitNs = penStrokeState.nextWaitNs(penTicksToNs(nowTicks));\n"
            "                    uint64_t waitTicks = 0;\n"
            "                    nanoseconds_to_absolutetime(waitNs ? waitNs : 1000000ull, &waitTicks);\n"
            "                    assert_wait_deadline((event_t)&gTouchWork, THREAD_UNINT, nowTicks + waitTicks);\n"
            "                } else\n"
            "#endif\n"
            "                assert_wait((event_t)&gTouchWork, THREAD_UNINT);\n"
            "                if (__atomic_load_n(&gTouchWork, __ATOMIC_ACQUIRE))\n"
            "                    clear_wait(current_thread(), THREAD_AWAKENED);\n"
            "                else thread_block(THREAD_CONTINUE_NULL);\n"
            "            }\n"
        ),
        "TouchProbe.cpp deadline wait while pen in range",
    )
    replace_exact(
        tp,
        (
            "            if (lidAction == TouchLidLift) {\n"
            "                publish(0, kNoContacts);\n"
            "                hadContacts = false;\n"
            "                native_touch_contacts = 0;\n"
            "            } else if (lidAction == TouchLidRebuild) {\n"
        ),
        (
            "            if (lidAction == TouchLidLift) {\n"
            "#if defined(XNU_TARGET_OS_OSX) && XNU_TARGET_OS_OSX\n"
            "                if (penStrokeState.inRange) releasePen();\n"
            "                penStream = false;\n"
            "#endif\n"
            "                publish(0, kNoContacts);\n"
            "                hadContacts = false;\n"
            "                native_touch_contacts = 0;\n"
            "            } else if (lidAction == TouchLidRebuild) {\n"
        ),
        "TouchProbe.cpp releasePen on lid/panel off",
    )
    replace_exact(
        tp,
        "            if (!(work & TouchFrameReady)) continue;\n",
        (
            "#if defined(XNU_TARGET_OS_OSX) && XNU_TARGET_OS_OSX\n"
            "            if (penStrokeState.inRange) {\n"
            "                const uint64_t wakeNs = penTicksToNs(mach_absolute_time());\n"
            "                const uint64_t coordAge = wakeNs >= penStrokeState.lastCoordNs ? wakeNs - penStrokeState.lastCoordNs : 0;\n"
            "                const bool checkNow = penStrokeState.tipDown\n"
            "                    ? (coordAge >= penStroke::pressedWakePollNs &&\n"
            "                       (wakeNs < lastPenPollNs || wakeNs - lastPenPollNs >= 20000000ull))\n"
            "                    : (coordAge >= penStroke::hoverPositionAgeNs);\n"
            "                if (checkNow) {\n"
            "                    uint32_t bp = 0, bb = 0;\n"
            "                    uint64_t bts = 0;\n"
            "                    bool bconn = false;\n"
            "                    samplePenBle(bp, bts, bb, bconn);\n"
            "                    const uint64_t afterNs = penTicksToNs(mach_absolute_time());\n"
            "                    lastPenPollNs = afterNs;\n"
            "                    const auto out = penStrokeState.onTimeoutTick(afterNs, bp, bts, bconn);\n"
            "                    emitPenOutput(out, bb, true);\n"
            "                }\n"
            "            }\n"
            "#endif\n"
            "            if (!(work & TouchFrameReady)) continue;\n"
        ),
        "TouchProbe.cpp pen timeout tick on wakeup",
    )
    replace_exact(
        tp,
        "                if (lidFeed.lifted || peekDataType == NVT_DATA_TYPE_AUX) {\n",
        "                if (lidFeed.lifted || (!penEnabled && peekDataType == NVT_DATA_TYPE_AUX)) {\n",
        "TouchProbe.cpp allow 0x1d pen frames when penEnabled",
    )
    replace_exact(
        tp,
        (
            "                s->lastType = type;\n"
            "                if (type != 2 && type != 4) break;\n"
        ),
        (
            "                s->lastType = type;\n"
            "#if defined(XNU_TARGET_OS_OSX) && XNU_TARGET_OS_OSX\n"
            "                const uint8_t *payload = s->frame + NVT_THP_HEADER_LEN;\n"
            "                if (penEnabled && payload[shengPen::kindOffset] == shengPen::kind) {\n"
            "                    native_pen_thp_diag[0] = native_pen_thp_diag[0] + 1;\n"
            "                    if (!penStream) {\n"
            "                        penStream = true;\n"
            "                        if (hadContacts) {\n"
            "                            publish(0, kNoContacts);\n"
            "                            hadContacts = false;\n"
            "                            native_touch_contacts = 0;\n"
            "                        }\n"
            "                        lastFingerCount = 0;\n"
            "                        emptyFingerFrames = 0;\n"
            "                        suppressFingerBurst = false;\n"
            "                    }\n"
            "                    shengPen::Point point = {};\n"
            "                    if (shengPen::decode(payload, NVT_THP_PAYLOAD_LEN, penStrokeState.inRange, point)) {\n"
            "                        touch_doze_contact(&doze, mach_absolute_time());\n"
            "                        uint32_t bp = 0, bb = 0;\n"
            "                        uint64_t bts = 0;\n"
            "                        bool bconn = false;\n"
            "                        samplePenBle(bp, bts, bb, bconn);\n"
            "                        const uint64_t nowNs = penTicksToNs(mach_absolute_time());\n"
            "                        lastPenPollNs = nowNs;\n"
            "                        const bool wasInRange = penStrokeState.inRange;\n"
            "                        const auto out = penStrokeState.onFrame(\n"
            "                            nowNs, point.x, point.y, point.tiltX, point.tiltY, bp, bts, bconn);\n"
            "                        emitPenOutput(out, bb, wasInRange);\n"
            "                    } else if (penStrokeState.inRange) {\n"
            "                        uint32_t bp = 0, bb = 0;\n"
            "                        uint64_t bts = 0;\n"
            "                        bool bconn = false;\n"
            "                        samplePenBle(bp, bts, bb, bconn);\n"
            "                        const uint64_t nowNs = penTicksToNs(mach_absolute_time());\n"
            "                        lastPenPollNs = nowNs;\n"
            "                        const auto out = penStrokeState.onMissedFrame(nowNs, bp, bts, bconn);\n"
            "                        emitPenOutput(out, bb, true);\n"
            "                    }\n"
            "                    break;\n"
            "                }\n"
            "                if (penStream && (type == 2 || type == 4)) {\n"
            "                    releasePen();\n"
            "                    penStream = false;\n"
            "                }\n"
            "#endif\n"
            "                if (type != 2 && type != 4) break;\n"
        ),
        "TouchProbe.cpp decode 0x1d stylus frames before finger filter",
    )
    replace_exact(
        tp,
        "                int n = nvt_touch_process(s->core, matrix, type, out, NVT_SLOTS);\n",
        (
            "                int n = nvt_touch_process(s->core, matrix, type, out, NVT_SLOTS);\n"
            "#if defined(XNU_TARGET_OS_OSX) && XNU_TARGET_OS_OSX\n"
            "                if (penEnabled && n >= 0 && !gScriptedDown) {\n"
            "                    if (n == NVT_SLOTS && lastFingerCount <= 2) {\n"
            "                        suppressFingerBurst = true;\n"
            "                        emptyFingerFrames = 0;\n"
            "                    }\n"
            "                    lastFingerCount = n;\n"
            "                    if (suppressFingerBurst) {\n"
            "                        emptyFingerFrames = n == 0 ? emptyFingerFrames + 1 : 0;\n"
            "                        if (emptyFingerFrames == 3) suppressFingerBurst = false;\n"
            "                        n = 0;\n"
            "                    }\n"
            "                }\n"
            "#endif\n"
        ),
        "TouchProbe.cpp finger burst guard when penEnabled",
    )

    # 6. board.toml: add touch-pen=1 & focus_pen = true to macos-27.3-26C5035r
    bt = device / "board.toml"
    replace_exact(
        bt,
        '"touch=4", "touch-hid=1", "touch-split=1", "buttons=1"',
        '"touch=4", "touch-hid=1", "touch-split=1", "touch-pen=1", "buttons=1"',
        "board.toml add touch-pen=1",
    )
    replace_exact(
        bt,
        '"gpu_backend" = "native"\n"fingerprint" = true\n',
        '"gpu_backend" = "native"\n"focus_pen" = true\n"fingerprint" = true\n',
        "board.toml enable focus_pen runtime",
    )
    # Sanity-check macOS kernel_args byte length (< 994 B limit)
    text = bt.read_text(encoding="utf-8")
    m = re.search(
        r'\["os_overrides"\."macos-27\.3-26C5035r"\."payload"\][\s\S]*?"kernel_args"\s*=\s*\[(.*?)\]',
        text,
    )
    if not m:
        raise SystemExit("[ERROR] Could not locate macOS kernel_args in board.toml")
    args_list = re.findall(r'"([^"]+)"', m.group(1))
    cmdline = " ".join(args_list)
    print(f"[check] macOS kernel_args length = {len(cmdline)} bytes (limit 994)")
    if len(cmdline) > 994:
        raise SystemExit(f"[ERROR] macOS kernel_args exceeds 994 bytes: {len(cmdline)}")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--core", type=Path, required=True)
    p.add_argument("--device", type=Path, required=True)
    p.add_argument("--hid", type=Path, required=True)
    p.add_argument("--novatek", type=Path, required=True)
    args = p.parse_args()

    patch_unixnu_core(args.core)
    patch_sheng_hid_input(args.hid)
    patch_sheng_novatek_touch(args.novatek)
    patch_sheng_device(args.device)
    print("ALL FOCUS PEN (M80p) PATCHES APPLIED SUCCESSFULLY.")


if __name__ == "__main__":
    main()
