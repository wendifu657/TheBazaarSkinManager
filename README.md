# 大巴扎皮肤管理器

适用于 Windows x64 上的 Steam 版《大巴扎》（The Bazaar）。支持皮肤导入、角色绑定、动作预览、动态头像、语音管理和皮肤制作。

**[下载最新版 BazaarSkinManager.exe](https://github.com/wendifu657/TheBazaarSkinManager/releases/latest/download/BazaarSkinManager.exe)**　·　[查看版本说明](https://github.com/wendifu657/TheBazaarSkinManager/releases/latest)

## 皮肤包下载

完整的 V1 皮肤 ZIP 可直接导入。管理器核对目标资源和素材后，按当前格式保存和导出，原 ZIP 保持不变。绑定时按角色和原版皮肤名称选择，同一角色下重名的皮肤会附上编号。

[第一期皮肤包与导入说明](https://github.com/wendifu657/TheBazaarSkinManager/releases/tag/skins-01)。下载所需的 ZIP 文件，在「皮肤库」点击「导入 ZIP」，无需解压。金龙支持点击、最后一命、战斗胜利和战斗失败四种动态头像交互。

| 皮肤 | 下载 | 语音条数 | 文件大小 |
| --- | --- | ---: | ---: |
| 金色威信·璐米欧儿（动态头像） | [Lumiore-Gold.zip](https://github.com/wendifu657/TheBazaarSkinManager/releases/download/skins-01/Lumiore-Gold.zip) | 39 | 33.1 MiB |
| Filene · 白霜龙人 | [Filene.zip](https://github.com/wendifu657/TheBazaarSkinManager/releases/download/skins-01/Filene.zip) | 35 | 8.0 MiB |
| Sekka · 命定之狐 | [Sekka.zip](https://github.com/wendifu657/TheBazaarSkinManager/releases/download/skins-01/Sekka.zip) | 35 | 22.1 MiB |
| Spinaria · 秘仪守护者 | [Spinaria.zip](https://github.com/wendifu657/TheBazaarSkinManager/releases/download/skins-01/Spinaria.zip) | 35 | 9.1 MiB |

## 首次使用

1. 先通过 Steam 安装游戏。2.0.0 适配游戏构建号 **27551845**。如果用过其他管理器，请先取消旧部署，确保游戏资源完整。
2. 只需下载 `BazaarSkinManager.exe`，放进游戏目录之外的可写文件夹。首次初始化至少预留 1.1 GB 空间，制作和部署皮肤需要额外空间。
3. 双击运行。管理器会查找游戏并在程序旁创建 `data-v2`。如果没找到游戏，请手动选择包含 `TheBazaar.exe` 的目录。
4. 初始皮肤库为空。在「皮肤库」导入皮肤 ZIP，也可以在「皮肤制作」中新建工程。
5. 在「角色绑定」中选择皮肤，点击「新增绑定」，按角色和原版皮肤名选中空闲槽位并确认。可以在「动作、头像与适配」中预览效果。
6. 退出游戏后点击「部署到游戏」。首次部署会按需安装 BepInEx 5。若提示冲突，可在「设置与诊断」查看详情。

## 在线更新

管理器默认在启动时检查更新。也可打开「设置与诊断」→「在线更新」→「检查更新」。确认安装后，管理器会尽量复用已有的程序片段。若网络不支持分段下载，管理器会询问是否下载完整程序。

- 保留程序文件名和同级的 `data-v2` 文件夹，里面有皮肤工程、绑定和部署备份。
- 发布页中的 `update.json` 供程序自动读取，无需手动下载或导入。
- 如果使用早期同版本测试包，请退出管理器，备份后手动替换程序，保留 `data-v2`。在线更新只提示更高版本。
- 游戏更新后如遇构建号不匹配，请先查阅发布说明。取消部署前请关闭游戏。

## 源码与文档

- [使用手册](docs/usage.md)介绍皮肤制作、动态头像、语音、绑定与部署。
- [构建说明](docs/build.md)列出了开发环境、依赖、编译和测试步骤。
- [下载源码 ZIP](https://github.com/wendifu657/TheBazaarSkinManager/archive/refs/heads/main.zip) 可获取当前 main 分支中的源码。普通玩家请使用页面顶部的程序下载链接。

这是玩家制作的非官方工具。程序和皮肤包分开下载。
