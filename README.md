<div align="center">
  <img src="web/logo.png" width="72" height="72" alt="FolioQuiz 项目标志">
  <h1>FolioQuiz</h1>
  <p><strong>从一份课件生成一套练习，让每一道题都能回到原文。</strong></p>
  <p>📑 PPTX / PDF　 ·　 🧠 智能组卷与审题　 ·　 📄 Word / JSON</p>
  <p><a href="#features">功能</a> · <a href="#agent">智能体如何组卷</a> · <a href="#start">快速开始</a> · <a href="#dev">开发与测试</a></p>
</div>

以《电路基础》为例，同样选 3 个考点、出 3 道题，按课件顺序取题覆盖了 2 个考点，优先覆盖策略选到了全部 3 个。展开一道题，可以查看它引用的原句、所在页和参考答案。

![电路基础规则出题对比，优先覆盖 3/3，课件顺序 2/3，下方展示逐题核对入口](docs/screenshots/coverage.png)

<a id="features"></a>
## 从课件到练习

| 功能 | 可以怎样使用 |
| --- | --- |
| 📚 **课件库与知识卡** | 导入 PPTX 或文字型 PDF，按课件和版本保存。对照原页编辑知识点、核心内容和适用条件，合并重复概念，停用无关片段。 |
| 🎯 **覆盖与补题** | 选择章节、考点和题量，查看哪些考点遗漏。补题可填入空位，或用遗漏考点替换重复覆盖题。 |
| 🧠 **智能组卷与审题** | 单选、判断、填空、简答可以混排。指定题型配额、记忆／理解／应用目标及提示量，查看每道题保留、重写或转人工核对的理由。 |
| 📝 **核对、导出与恢复** | 修改题干、选项、答案和解析，导出学生练习版 Word、解析版 Word 或 JSON。从历史恢复时可查看当时的知识卡与题目版本。 |

<details>
<summary>查看课件库界面</summary>

![课件库中的电路基础和数字电路样例，可打开整理知识卡或直接出题](docs/screenshots/library.png)

</details>

<a id="agent"></a>
## 智能体如何组卷

在**覆盖驱动组卷**中，模型读取目标、当前题位和上一步执行结果，自主选择查看原文、写题、检查覆盖、审题或结束。程序校验证据编号、题型配额和结束条件，每次任务最多运行 8 步。展开执行轨迹，就能看到每步选择的工具及其结果。

在一次 DeepSeek 审题盲测中，草稿把“串联电路中各段电压一定相同”判为正确。智能体对照第 3 页的串联关系，将答案改为“错误”。展开题卡上的「智能审题」可以对照原答案和修订理由，再打开课件原文做人工核对。

![电阻串联判断题的审题记录，展示第 3 页来源、修订后的答案和原答案](docs/screenshots/question-review.png)

<details>
<summary>展开覆盖驱动组卷的完整执行轨迹示例</summary>

![覆盖智能体逐步查看证据、写入题目、核查覆盖、审题并结束](docs/screenshots/agent-trace.png)

</details>

<a id="start"></a>
## 快速开始

在 Windows 上使用 Python 3.13，进入仓库目录后运行：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe run_web.py
```

浏览器会打开 [本机工作台](http://127.0.0.1:8871)。注册并登录，在「课件库管理」导入 [电路基础样例](样例/电路基础.pptx)，点击「直接出题」，选 3 个考点、题量设为 3，即可体验上图的本地规则对比。规则模式无需 API Key。

**使用模型**时，在「模型设置」保存并启用所选服务商的 API Key，再回到出题页选择公司和模型。智能组卷使用已确认的知识卡。系统支持 DeepSeek、阿里云百炼、Moonshot、OpenAI、xAI、Anthropic 和智谱。已有真实联调记录的是 DeepSeek，其他适配器通过模拟接口测试。

课件和历史默认保存在本机 `data/`，可通过 `COURSEWORK_DATA_DIR` 指定数据目录。模型任务会将本次选中的课件片段发送给选定服务商，按该账号计费。密钥按账号加密，并使用 Windows DPAPI 保护。

<a id="dev"></a>
## 开发与测试

后端采用 Python、FastAPI 和 SQLite。浏览器前端使用原生 JavaScript，由应用直接提供静态资源。

| 入口 | 内容 |
| --- | --- |
| [课件处理](backend/coursework/) | 解析、知识卡编辑、规则出题、覆盖与补题 |
| [模型与智能体](backend/models/) | 服务商调用、组卷工具、审题与证据检查 |
| [浏览器界面](web/) | 课件库、出题工作台、模型设置与历史记录 |
| [回归测试](tests/) | 课件、账号隔离、模型接口、智能体和导出测试 |

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m unittest discover -v
```

默认回归测试使用临时数据和模拟模型响应。另可运行 [规则对比实验](scripts/run_experiments.py)，其中公开课件样本的下载地址及 SHA-256 见[来源记录](真实课件/来源记录.json)。
