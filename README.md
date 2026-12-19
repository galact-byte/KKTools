<p align="center">
  <img src="assets/kktools.png" alt="KKTools Logo" width="96" height="96">
</p>

<h1 align="center">KKTools</h1>

<p align="center"><strong>恋活角色卡与 Mod 工具箱</strong></p>
<p align="center">浏览收藏、编辑角色、检查依赖、打包分享，在一个工作台里完成。</p>

<p align="center">
  <a href="https://github.com/galact-byte/KKTools/releases/latest"><img src="https://img.shields.io/github/v/release/galact-byte/KKTools?style=flat&amp;label=Release&amp;color=7b9fc4" alt="最新版本"></a>
  <img src="https://img.shields.io/badge/Windows-10%20%2F%2011%20x64-7b9fc4?style=flat" alt="Windows 10 / 11 64 位">
  <img src="https://img.shields.io/badge/游戏-KK%20%2F%20KKS-c28fa7?style=flat" alt="支持 KK / KKS">
</p>

<p align="center">
  <a href="https://github.com/galact-byte/KKTools/releases/latest"><strong>下载最新版</strong></a> ·
  <a href="#开始使用">开始使用</a> ·
  <a href="#功能一览">功能一览</a> ·
  <a href="https://github.com/galact-byte/KKTools/issues">问题反馈</a>
</p>

<p align="center">
  <img src="docs/images/kktools.png" alt="KKTools 卡片画廊，展示角色卡预览、筛选和角色档案" width="100%">
</p>

## 开始使用

从 [最新版本](https://github.com/galact-byte/KKTools/releases/latest) 下载 **KKTools.exe**，放进可写的独立文件夹，双击运行，无需安装 Python。

适用于 **Windows 10 / 11（64 位）**，需要 Microsoft Edge WebView2 Runtime；启动提示缺少组件时，请安装[微软官方运行时](https://developer.microsoft.com/microsoft-edge/webview2/#download-section)。

1. **设置目录** — 在「外观与设置」配置 KK / KKS 游戏目录和额外 Mod 目录。
2. **加载收藏** — 在「Mod 仓库」扫描索引，再去「卡片画廊」选择卡片目录。
3. **浏览与编辑** — 点击卡片查看预览，双击角色卡原地编辑。保存时可选择另存，覆盖原卡时自动保留 `.bak` 备份。

## 功能一览

| 功能 | 可以做什么 |
| :--- | :--- |
| **卡片画廊** | 浏览、搜索和筛选 KK / KKS 卡片，按作者分组、本机修正作者信息，添加自定义标签。 |
| **角色与场景** | 编辑角色档案和封面，单张或批量转换 KK / KKS 角色卡；分析 Studio 场景、提取内嵌角色。 |
| **Mod 管理** | 扫描 zipmod、检查缺失依赖、按作者整理、归档所选卡片未引用的 Mod，通过清单对账并导出补齐包。 |
| **打包分享** | 普通 ZIP、加密、图片或视频载体、分卷；按角色导出卡片与依赖，也可为每个文件单独生成分享包。 |
| **[配布包智能安装](#配布包智能安装)** | 识别配布包中的角色卡、服装卡、场景和 Mod，预览安装位置，检查重复和冲突，确认后复制。 |
| **导入与整理** | 导入分享包，预览后自动归位到游戏目录，分类整理卡片。 |
| **工作台** | 四套主题、壁纸融合、操作日志与版本更新；导出卡片列表 CSV、角色档案 JSON 和场景分析 JSON / TXT。 |

### 配布包智能安装

支持文件夹、ZIP、7z、RAR 和分卷压缩包，也可以选择单个文件。请把配布包放在游戏目录之外。分卷放在同一文件夹中，选择首卷即可。有密码的压缩包请先解压。用 KKTools 制作的分享包仍可从「导入分享包」打开。

普通 ZIP 的旧编码文件名会结合目录结构自动识别，支持中文、日文、韩文、俄文和西欧常用编码。无法可靠还原时，清单保留原来读到的名称并用红字提醒。建议先解压、核对并重命名，再选择解压后的文件夹。

扫描时自动忽略符号链接、重解析点和不支持的文件类型，不计入清单。Mod 内含链接时会忽略整份 Mod，分卷中有链接时会忽略整组分卷。

1. 在「外观与设置」填写恋活（KK）或恋活2（KKS）的游戏根目录，点击「保存全部设置」。要同时安装到两代游戏，请先设置两个不同且互不包含的根目录。
2. 打开「分享与整理 → 配布包智能安装」，选择目标游戏和覆盖方式。拖入一个文件或文件夹即可自动预览，也可以用「选择文件」或「选择文件夹」，再点「只读预览」。
3. 核对安装位置。需要转换的角色卡，请逐张勾选卡片旁的转换选项。展开条目可查看作者、Mod GUID、卡片引用和冲突原因。搜索和筛选只改变列表显示。
4. 退出游戏、工作室和启动器，点击「安装」并确认清单。程序会重新核对来源和目标，处理所有标为「安装」或「覆盖」的文件，保留源文件。

**遇到损坏文件时**　如果压缩包能完整解开，但其中一张卡或一个 Mod 损坏，清单只跳过该文件并显示原因。文件夹中的散装文件也按此处理。如果压缩包本身无法解开、缺少分卷或 CRC 校验失败，预览会列出出错的压缩包和原因，跳过整包，继续检查其他来源。即使损坏的是不安装的附件，整包也无法通过完整性校验。只有 UAR 数据异常的卡片按下方「不建议安装」规则处理。

**角色卡跨代安装**

- 只选一代游戏时，仅另一代的角色卡可以勾选转换。例如，目标为恋活2时，勾选一张恋活角色卡，就会把转换副本装入恋活2。
- 选择「KK/KK2」时，原卡分别安装到对应的游戏。勾选某张角色卡后，还会给另一代游戏安装一份转换副本。

转换沿用工具箱的角色卡互转功能，副本命名为 `原名-KKTools自动转换.png`，原文件不变。独立服装卡和场景不参与转换。请手动核对插件和 Mod 在目标游戏中的兼容性。

| 覆盖方式 | 安装时如何处理 |
| :--- | :--- |
| **仅覆盖升级的 Mod**（默认） | 只覆盖已勾选升级的 Mod。同名但内容不同的卡片自动编号，已有的鞋跟配置保留。 |
| **覆盖时提醒** | 确认安装后，如需覆盖，程序会一次列出所有待覆盖文件，请你再次确认。 |
| **静默覆盖** | 仍需确认安装，之后不再单独询问是否覆盖。 |

**Mod 版本选择**

- 每个目标游戏按 GUID 单独选版。程序比较 manifest 的数字版本号，例如 `1.10` 高于 `1.9`。配布包内优先采用最新版。若游戏中唯一的旧版位于 `mods/KKTools` 且通过核验，默认勾选升级。新版即使改了文件名，也会沿用原安装路径。已装版本更高时不会降级。
- 升级前会提醒你检查其他卡片的兼容性。程序只核对本批角色卡和服装卡。若旧版物品表中有卡片引用的类别和原始 Slot，而新版缺少这一项，清单会标明受影响的卡片和物品，默认取消勾选新版 Mod。你可以保留旧版并安装卡片，也可以手动勾选新版。物品只改了名称且类别和 Slot 不变时，不会触发这条提示。
- 重复内容不会再次复制。版本号无法比较、同一最高版本内容不同、已有多份同 GUID 文件或需要改动手装目录时，不自动替换。单目标跳过未解决的冲突项。**双目标安装**时，任一游戏还有未解决的 Mod 或鞋跟配置冲突，两边都不会写入。

「覆盖时提醒」和「静默覆盖」还允许覆盖核验通过的同名同类卡片、同名 Stiletto 配置，以及双方都未标版本的同名同 GUID 受管 Mod。安装前按卷检查暂存和回滚空间。覆盖前，旧文件移入游戏根目录下的 `.kktools-backups/<批次>/<原相对路径>.bak`，例如 `.kktools-backups/<批次>/mods/KKTools/old.zipmod.bak`。如回滚未完成，错误提示会列出需要检查的文件。

| 文件 | 游戏根目录下的安装位置 |
| :--- | :--- |
| 角色卡 | `UserData/chara/female` 或 `UserData/chara/male` |
| 服装卡 | `UserData/coordinate` |
| Studio 场景 | `UserData/studio/scene` |
| Mod | `mods/KKTools`，保留完整的 zipmod 或 Mod ZIP |
| 高跟鞋插件 Stiletto 配置 | 核实鞋名、参数和插件加载版本后，按版本放入 `BepInEx/config/Stiletto/Heels` 或 `BepInEx/Stiletto` |

安装预览按目标游戏将角色卡和服装卡的 UAR ModID 与 Mod 清单的 GUID 匹配。同一张卡多次引用同一个 GUID 只计一次。展开卡片可查看随本次配布一同安装、游戏已安装和可能缺失的 Mod 数量，以及可能缺失的 Mod 清单。GUID 匹配不保证包内包含每个物品。高跟鞋配置仍需核对属性、类别、原始 Slot 和鞋名。

**不建议安装**　如果 UAR 数据格式损坏、任一记录无法解码，或必填字段 `ModID`、`Property`、`CategoryNo`、`Slot` 缺失或无效，整张卡默认不勾选。展开条目可查看具体错误。仍要安装时请手动勾选「仍安装此卡」，原卡和跨代转换副本分别选择。缺少 KKEx、缺少 UAR 或 UAR 列表为空时，卡片照常安装。仅由未勾选卡片引用的 Mod 和鞋跟配置不会随卡安装。

安装或覆盖 Mod 后会自动更新 Mod 仓库、缺失检测和分享导出共用的索引。首次建立索引时会扫描已配置的目录。

游戏的 `mods` 文件夹和 Sideloader 额外目录都计入「游戏已安装」。仅在 KKTools 配置的独立 Mod 仓库中找到的 Mod 会标为「仅仓库有」，需要另行安装。工具不会联网补齐 Mod，也不会自动安装插件 DLL、程序、说明图或单独的贴图。

无法区分 KK / KKS 的服装卡或场景会按所选游戏安装。选择「KK/KK2」时，两边各复制一份，不覆盖已有文件。场景依赖仍需手动核对。

### 使用范围

- **卡片兼容**：服装卡支持识别和整理；档案编辑和 KK / KKS 互转仅针对角色卡，转换默认另存。游戏内及全部第三方卡片、Mod 的兼容性尚未验证。
- **依赖检查**：依据卡内记录与本地索引检测，不会联网下载 Mod。未引用归档只以本次选中的卡片为依据，请先检查范围。
- **载体格式**：图片和视频载体采用本工具的封装方式，不保证与其他工具的专有格式互通。
- **损坏恢复**：打包时勾选附带恢复记录，并将 `.kkrec.json` 与产物一起保留。「解包与打包 → 校验与修复」可尝试修复末尾最多 64 KiB 的损坏或截断，整文件校验通过后生成新副本；其他位置的损坏无法恢复。

## 升级与反馈

**升级** — 在设置中检查更新，或退出程序后用新版 EXE 替换旧文件。保留同目录的以下文件即可保留本地数据：

| 文件 | 保存内容 |
| :--- | :--- |
| `config.json` | 设置 |
| `mod_index.json` | Mod 索引 |
| `card_tags.sqlite3` | 卡片标签 |

标签按本地文件路径关联，不写入卡片；移动或改名后不会自动跟随。

**反馈** — 遇到错误，可在「运行日志」打开日志目录，将出错时间和相关日志附到 [Issues](https://github.com/galact-byte/KKTools/issues)。

## 许可证与第三方声明

本项目采用 **MIT 许可证**，详情见 [LICENSE](LICENSE)。

### 第三方程序

[THIRD-PARTY-NOTICES.txt](THIRD-PARTY-NOTICES.txt) 汇总了随 KKTools 分发的第三方程序的版权声明、许可条款和源码获取方式。

发行版内置 **7-Zip**（Copyright © 1999–2026 Igor Pavlov）。CI 使用未经修改的官方源码编译 Windows x64 版 `7z.exe` 和 `7z.dll`。KKTools 通过独立进程调用 `7z.exe` 读取和解压配布包。

- **许可证**　7-Zip 主要采用 **GNU LGPL 2.1 或更高版本**。`7z.dll` 中的部分 RAR 解压代码还受 **unRAR 许可限制**，另有部分代码采用 BSD 两条款或三条款许可证。完整条款见 [THIRD-PARTY-NOTICES.txt](THIRD-PARTY-NOTICES.txt)。
- **源代码**　在对应的 Release 展开「第三方程序、许可证与源代码」即可下载构建所用的源码包。也可从 [7-Zip 官网](https://www.7-zip.org/) 获取[同版 26.06 源码](https://github.com/ip7z/7zip/releases/download/26.06/7z2606-src.tar.xz)。

## 从源码运行

<details>
<summary>从源码运行、测试与打包</summary>

在 Windows x64 上准备 Python 3.10+、Node.js 22.6+ 和 WebView2 Runtime。默认使用预编译版 7-Zip，无需安装 7-Zip 或 Visual Studio。

```powershell
python -m pip install -r requirements.txt
python scripts/build_7zip.py
cd web
npm ci
npm run build
cd ..
python main.py
```

**本地开发**

`python scripts/build_7zip.py` 等同于加上 `--prebuild`。脚本优先下载 KKTools Release 中的 `7z2606-windows-x64.zip`，按 GitHub 提供的 SHA-256 校验。项目尚未发布该版本的工具包或遇到 API 限流时，脚本会校验官方的 `7zr.exe` 和 `7z2606-x64.exe`，用前者提取并校验文件，不运行安装程序。

工具保存在 `build/third-party/7zip/26.06/`，无需提交。准备一次后即可直接运行 `python main.py`。如果只使用文件夹、普通 ZIP 和其他不依赖 7-Zip 的功能，可以跳过这一步。离线开发时可分别将 `KKTOOLS_7ZIP_SFX` 和 `KKTOOLS_7ZR` 指向上述官方安装包和精简解压器。

**测试与打包**

在仓库根目录运行以下命令。首次本地打包若未准备解压工具，PyInstaller 会自动使用预编译模式。

```powershell
python -m pip install pytest pyinstaller
python -m pytest -q
node --experimental-strip-types --test web/tests/distribution.test.mjs
python -m PyInstaller --noconfirm KKTools.spec
```

**从源码编译 7-Zip**

CI 在 Windows x64 上运行以下命令。本地复现需要 Visual Studio 2022 的 MSVC x64 C++ 生成工具和 Windows SDK，建议使用 x64 Native Tools 命令提示符。

```powershell
python scripts/build_7zip.py --cibuild
```

脚本校验官方 `7z2606-src.tar.xz` 的 SHA-256，用 Python 解包，再通过 NMAKE 编译 `7z.exe` 和 `7z.dll`。离线编译可将 `KKTOOLS_7ZIP_SOURCE` 指向同一源码包。CI 编译失败时停止构建，不回退到预编译版。

首次发布某个 7-Zip 版本时，CI 将原始源码包和开发用预编译 ZIP 附加到 KKTools Release。后续版本沿用首次发布的源码链接，并核对附件摘要。请保留这些附件。

PyInstaller 将第三方声明内置到 `KKTools.exe`，同时在发布目录中生成一份 `THIRD-PARTY-NOTICES.txt`。发行版用户无需另装 7-Zip。

</details>
