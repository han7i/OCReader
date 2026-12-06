# OCReader · 上古汉语拟音标注阅读器

本地运行的阅读器：读取 **txt / epub**，为文中每个汉字标注上古汉语拟音或谐声域，点击汉字弹出浮动窗口查看拟音表中的全部字段。

![screenshot](.\Sample\screenshot.png)

## 启动

```bat
start.bat                       :: Windows，双击即可，打开独立软件窗口
```

或命令行：

```bash
python run.py                              # 打开独立软件窗口（自动降级，见下）
python run.py Sample/莊子.txt          # 启动并直接打开指定文件
python run.py --mode app                   # 强制用 Edge/Chrome 的「应用窗口」
python run.py --mode browser               # 强制用普通浏览器标签页
python run.py --port 9000 --no-browser    # 指定端口 / 只起服务不开界面
```

服务只监听 `127.0.0.1`（默认端口 8765，被占用时自动顺延）。**关闭软件窗口即自动退出服务。**

### 界面外壳（三级自动降级）

| 级别 | 方式 | 说明 |
| --- | --- | --- |
| 1 `native` | pywebview + WebView2 | 真正的原生窗口，可用系统文件对话框。需 `pip install pywebview` |
| 2 `app` | Edge / Chrome `--app` 模式 | 无标签栏、无地址栏的独立窗口，独立进程 + 独立配置目录，**零额外依赖**（默认实际用的就是这一级） |
| 3 `browser` | 普通浏览器标签页 | 兜底；此时需手动关闭控制台或按 Ctrl+C 退出 |

### 依赖

- Python 3.9+（仅用标准库，无第三方 Web 框架）
- `opencc`（**可选**）：简体→繁体转换。已安装则自动使用工作区 `OpenCC/` 下的词典；
  未安装时程序照常运行，只是「简体→繁体」不生效并在界面上提示。安装：`pip install opencc`
- `pywebview`（**可选**）：装了才尝试第 1 级原生窗口，否则直接用第 2 级。
- `fonttools`（**仅重新生成字体子集时需要**）：`python tools/build_fonts.py`

## 功能

| 功能 | 说明 |
| --- | --- |
| 打开文件 | 顶栏「打开文件」、拖拽文件到窗口，或侧栏/首页的示例文件按钮。支持 txt（自动识别 utf-8 / gb18030 / big5 / utf-16）与 epub（按 spine 顺序解析章节与目录） |
| 简繁转换 | 顶栏「简体→繁体」勾选框，**在读取文件时**生效（勾选后打开的简体会被转为繁体再标注） |
| 标注内容 | 「拟音」显示 json 的 `音`；「谐声域」显示 `諧聲域`；「不标注」只保留点击查看。多音字全部显示，用 ` / ` 分隔，多音字的标注用另一种颜色 |
| **排版设置** | 顶栏「排版设置」：**正文**与**标注**分别设置字体（**下拉选择**：项目内置字体 + 系统已安装字体）、字号、字重（普通 / 加粗），互不影响，带实时预览；另有行距、主题（浅色 / 护眼 / 深色）。所有设置自动记忆 |
| 浮动窗口 | 点击任意汉字弹出：显示该字所有读音的 `音`、`諧聲域`、`拼音`、`推導音韻地位`、`推導中古音`、`推導普通話`、`聲首`、`注釋`、`總出現次數`、`見西周`、`見詩經韻`、`見戰國韻`、`少見詞出處`、`釋義`（按语 + 义项）、Wiktionary 词源与后代语言。窗口可拖动，Esc 或点击外部关闭 |
| 联动查询 | 窗口内点击「声首」跳到该字；点击谐声域徽标列出同域全部字（均可继续点击） |
| 目录 / 检索 | 侧栏目录跳转；全文检索并高亮定位到段落 |
| 阅读进度 | 按书名 + 字数记住每本书的章节与段落，下次打开自动续读 |
| 覆盖率统计 | 侧栏显示全书汉字数、已标注比例与「未收录字」列表 |


## 目录结构

```
OCReader/
├─ run.py                启动入口
├─ start.bat             Windows 启动脚本
├─ ocreader/
│  ├─ config.py          路径配置
│  ├─ pboc.py            拟音表加载与索引
│  ├─ convert.py         OpenCC 简繁转换封装
│  ├─ books.py           txt / epub 解析
│  ├─ server.py          本地 HTTP 服务与 API
│  ├─ desktop.py         独立软件窗口外壳（native / app / browser 三级降级）
│  └─ static/            index.html / style.css / app.js
├─ tools/build_fonts.py  字体子集化工具（换了拟音表或加了新字体后重跑一次）
├─ PBOC/                 拟音表 json（取目录下最大的 *.json）
├─ OpenCC/               简繁转换词典（s2t.json + *.ocd2）
├─ Fonts/                原始字体 + subset/ 子集与 manifest.json（实际加载的是子集）
├─ Sample/               示例文件
└─ .cache/               本地缓存（系统字体清单），可随时删除
```

## 拟音表格式

`PBOC/*.json` 为数组，每项是一个字的一条读音（同一个「字」出现多次即为多音字，全部保留）：

```json
{
  "字": "夫", "音": "pa", "諧聲域": "PA", "拼音": "pa",
  "推導音韻地位": "幫三C虞平", "推導中古音": "pɣo", "推導普通話": "fū",
  "聲首": "夫", "注釋": "...", "總出現次數": 5467, "見西周": 63,
  "見詩經韻": "√", "見戰國韻": "√", "少見詞出處": "山海經",
  "釋義": ["按语", ["义项一", "义项二"]],
  "en.wiktionary/Chinese/Etymology": "...", "en.wiktionary/Chinese/Descendants": "..."
}
```

替换拟音方案时，只要保持上述字段名即可直接使用；若缺少 `音` / `諧聲域`，标注处显示 `?`。
换了拟音表后建议重跑 `python tools/build_fonts.py`，让字体子集覆盖新出现的符号。

## 常见问题

- **打开后提示「未安装 opencc 模块」**：`pip install opencc`，或取消勾选「简体→繁体」直接阅读原文。
- **端口被占用**：程序会自动换端口，以控制台打印的地址为准；也可用 `--port` 指定。
- **生僻字显示为方块**：正文默认字体已覆盖拟音表全部收字；若换了拟音表后出现方块，重跑 `tools/build_fonts.py`（会按新拟音表重新裁剪子集）。
- **「加粗」看起来没变化**：只有 `OCReader Kai`（霞鹜文楷）与系统字体带真实粗体；`OCReader Body` / `OCReader IPA` 只有一个字重，加粗由浏览器合成。想要真实粗体，把字体切到霞鹜文楷或系统宋体 / 黑体。
- **下拉里没有某个系统字体**：只列含汉字（正文）或含 IPA 符号（标注）的字体；装好新字体后删掉 `.cache/system-fonts.json` 重启即可。
- **窗口没自动打开**：控制台会打印实际地址，手动用浏览器打开即可；也可用 `--mode browser`。
- **关掉窗口后服务没退出**：应用窗口模式下靠前端心跳判定（超时 90 秒），极端情况下可手动关掉控制台窗口。

## 来源与许可

### 拟音数据

`PBOC/上古汉语音节表 26.11.21.json`（上古汉语音节表 / PBOC，Philology-Based Old Chinese）来自
**<https://github.com/Qwert-ly/xtext>**，由 **Nulll** 整理维护。

- 该数据集按 **CC BY 4.0** 授权，署名要求：署名「Nulll (PBOC / Philology-Based Old Chinese)」、附上仓库或查询页链接，并**标明数据版本号**。
- 本项目使用的数据版本：**26.11.21**（PBOC 每月 21 日更新，引用时请注明所用版本）。
- 上游说明：<https://github.com/Qwert-ly/xtext> · 在线查询：<https://qwert-ly.github.io/xtext/> · 数据说明：<https://zhuanlan.zhihu.com/p/12987993957>

### 示例文件

| 本地文件 | 来源 | 上游路径 |
| --- | --- | --- |
| `Sample/莊子.txt` | <https://github.com/aboutworks/books>（中國古代基本典籍） | `子书/莊子.txt` |
| `Sample/尚书.epub` | <https://github.com/JINGBODAI/ChineseClassicaPublicBooks>（传硕公版书） | `尚书.epub` |

两份文件与上游逐字节一致（已用 SHA-256 核对）。两个上游仓库均未声明开源许可（`license: null`），其 README 分别说明为「公共版权书籍」与网络搜集的电子文本；示例文件仅供本项目演示与测试使用，如需再分发请自行确认权利状况。

### 简繁转换词典

`OpenCC/` 下的 `s2t.json` / `t2s.json` 及 `*.ocd2` 词典来自 **OpenCC**（<https://github.com/BYVoid/OpenCC>，Apache-2.0）。

### 字体

| 字体（`Fonts/`） | 用途 | 权利与许可 |
| --- | --- | --- |
| `BabelStoneHan.ttf`（BabelStone Han 16.0.3，巴贝斯通汉） | 正文默认 | © 1994-1999 Arphic Technology；© 2009-2025 Andrew West，**Arphic Public License**（个人与商业均可自由使用、修改、再分发；修改版须改名且不得沿用 "BabelStone"）。<https://www.babelstone.co.uk/Fonts/Han.html> |
| `HanaMinB.ttf`（花园明朝 B，2017-09-04） | 生僻字兜底 | © GlyphWiki Project，**花园字体许可 + SIL OFL 1.1 双许可**（可自由使用、修改、商用、再分发）。<https://glyphwiki.org/hanazono/>，许可全文见 `Fonts/licenses/Hanazono-LICENSE.txt` |
| `LXGWWenKai-Regular.ttf` / `-Medium.ttf`（霞鹜文楷 v1.530） | 楷体备选（含加粗字重） | © 2021-2026 LXGW，**SIL Open Font License 1.1**。<https://github.com/lxgw/LxgwWenKai> |
| `DoulosSIL-Regular.ttf`（Doulos SIL 7.000） | 标注（IPA 符号） | © 1994-2025 SIL Global，**SIL Open Font License 1.1**（<https://openfontlicense.org>），声明保留字体名 "Doulos" 与 "SIL" |

`Fonts/subset/` 下的子集由 `tools/build_fonts.py` 裁剪而来，属于**修改版**，因此内部家族名一律改成 `OCReader *`（Arphic Public License 与 OFL 的保留字体名条款都要求修改版改名），版权与许可声明原样保留：

| 子集 | 源自 | 内部家族名 |
| --- | --- | --- |
| `OCBody.ttf` | BabelStone Han | `OCReader Body` |
| `OCRare.ttf` | 花园明朝 B | `OCReader Rare` |
| `OCKai.ttf` / `OCKai-Bold.ttf` | 霞鹜文楷 Regular / Medium | `OCReader Kai`（400 / 700） |
| `OCIPA.ttf` | Doulos SIL | `OCReader IPA` |

`.gitignore` 排除 `Fonts/` 下的**原始字体**（体积约 140MB），只保留 `Fonts/subset/` 子集与 `manifest.json`；克隆后如需重新生成子集，请按上表自行下载原始字体放进 `Fonts/` 再跑 `python tools/build_fonts.py`。

### 开发

本项目由 **MiniMax-M4** 协助开发。