# 小米平板 6S Pro (8+256GB) macOS 27.3 双系统云端自动构建仓库

本仓库用于通过免费 GitHub Actions (`macos-26`) 编译 **最新主线 `UniXNU-sheng` 的 8 GB + 独立分区版 macOS 27.3**：
- 自动给 `ShengUfs` 和 `UniXNU` 打独立分区补丁，只读写独立 GPT 分区（默认 `unixnu`），**绝对不碰安卓 `userdata`**；
- 使用最新主线 `header_version = 4` + `embed_ramdisk_in_kernel = true` + `--ram 8gb`（生成 `boot-8gb.img`，≤ 192 MiB）+ `NativeMetal` + 16K/4K 混合页；
- 自动同时构建 `boot-8gb.img`、`unixnu-root.img` 和 `data.dbr`，加密后自动存进 **Release 草稿**。

## 使用步骤（3 分钟配完）

1. 在 GitHub 新建一个 **Public** 仓库（Public 仓库用标准 macOS runner 不扣私有额度，所有设备产物都会用你的 `age` 公钥加密且只存草稿 Release，别人看不见也解不开）。
2. 把本目录推到这个仓库：
   ```powershell
   cd c:\Users\v7v\Desktop\unixnu\github-build-repo
   git init -b main
   git add .
   git commit -m "init sheng macos 8gb dualboot"
   git remote add origin https://github.com/<你的用户名>/<仓库名>.git
   git push -u origin main
   ```
3. 在仓库 **Settings → Secrets and variables → Actions** 中配置 3 项：
   - **Secrets（机密）**：
     - `UNIXNU_UNIQUE_CHIP_ID`：填你解锁后 `fastboot getvar cpuid` 查到的十六进制 CPUID（去掉 `0x`）
     - `UNIXNU_LAB_PASSWORD`：你想要的 macOS `unixnu` 管理员初始密码
   - **Variables（变量）**：
     - `UNIXNU_ARTIFACT_RECIPIENT`：填本地 `age-keygen.exe` 生成的 `age1...` 公钥（私钥只保存在你电脑上！）
4. 点开 **Actions → sheng macOS 8GB dual boot (mainline) → Run workflow**：
   - `partition_name`：`unixnu`
   - `partition_gib`：`122`（或按你实际分出的大小填）
   - `data_gib`：`100`（比 `partition_gib` 少 20~22 即可）
5. 构建完成后，到仓库 **Releases** 打开最新的 Draft Release，把所有附件下载到本地，用上层目录的 `scripts\decrypt-and-unpack.ps1` 一键校验解密解压。
