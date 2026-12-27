# 从源码构建大巴扎皮肤管理器

## 构建环境

- Windows x64、PowerShell 7、Python 3.13 x64（包含 Tk）和 .NET 6 x64 运行时。
- Steam 版《大巴扎》，2.0.0 对应构建号 `27551845`。构建脚本从游戏目录读取 Unity、FMOD 和 Spine 程序集。
- 游戏目录的 `BepInEx/core` 中需有 `BepInEx.dll` 和 `0Harmony.dll`。也可以用单独的构建目录，按原有相对路径放入本机游戏的 `TheBazaar_Data/Managed` 和 BepInEx 的 `BepInEx/core`。编译不会向游戏部署插件。

## 构建步骤

在仓库根目录打开 PowerShell 7。以下示例使用 Steam 默认路径，请按实际安装位置修改 `$game`。

```powershell
$game = Join-Path ${env:ProgramFiles(x86)} 'Steam\steamapps\common\The Bazaar'
py -3.13 -m venv .venv-manager
$py = (Resolve-Path .\.venv-manager\Scripts\python.exe).Path
& $py -m pip install -r requirements-lock.txt
.\prepare-deps.ps1
.\build.ps1 -GameRoot $game -Python $py
```

`prepare-deps.ps1` 从上游下载 [BepInEx 5.4.23.5](https://github.com/BepInEx/BepInEx/releases/tag/v5.4.23.5) 和 [SpineSkeletonDataConverter 3.8](https://github.com/wang606/SpineSkeletonDataConverter/releases/tag/v3.8)，分别放到 `third_party/BepInEx` 和 `spine-converter`，并校验 SHA-256。已有同名文件时脚本只校验，不覆盖。手动准备好文件后可用 `.\prepare-deps.ps1 -Offline` 检查。请查看各组件随附的许可和声明。

输出位于 `dist/大巴扎皮肤管理器.exe`。可使用 `-RuntimeOnly` 只编译游戏插件。启动本地构建时，请把程序放在游戏目录外的独立文件夹，避免与日常使用的皮肤库混用。

## 单元测试

准备好依赖后，在仓库根目录执行以下命令。

```powershell
$env:PYTHONUTF8 = '1'
$env:PYTHONPATH = (Resolve-Path .\tools).Path
& $py -m unittest discover -s tests -p 'test_*.py'
```

`tests` 中其他脚本用于集成测试，部分需要已初始化的测试库、游戏文件或部署记录。源码模式可通过 `BAZAAR_V2_HOME` 指定独立的测试目录。运行 PowerShell 集成测试时需传入 `-GameRoot $game`。

## 代码结构

| 目录 | 内容 |
| --- | --- |
| `tools` | 管理器界面、皮肤编辑、绑定、部署和在线更新 |
| `src/BazaarSkinManager.Runtime` | BepInEx 插件、动画与语音替换 |
| `src/Preview` | Spine 预览播放器 |
| `manager` | 角色槽位适配、语音路由、首次初始化校验清单 |
| `tests` | 单元测试和集成测试 |

## 构建与发布的区别

本地构建无需签名私钥，不要传入 `-Release`。仓库只包含用于验证更新的公钥。自行维护分支时，请检查 `tools/online_update.py` 中的更新源和 `tools/update_key.py` 中的公钥，避免自用改动被上游更新覆盖。

游戏文件、预览背景图、个人皮肤库及第三方二进制文件均未提交。构建产物可能因打包环境和附加资源不同而与发行版的文件哈希不同。
