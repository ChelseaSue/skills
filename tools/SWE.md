# Windows 与 WSL2 共用 SWE skills

在仓库根目录执行以下命令。两端可以共用源码和模板。每个系统单独安装工具、创建虚拟环境，分别生成 cscope 索引和 Ceedling 构建产物。配置文件中优先用相对路径和正斜杠。已有项目保留用例、基线和人工修改，更新生成的 project.yml 前先比较差异。

## WSL2（Ubuntu）

已有依赖可以跳过。用 Linux 版 Node.js 和 npm 安装 Mermaid CLI，设置 `PUPPETEER_EXECUTABLE_PATH` 时指向 Linux 浏览器。

```bash
sudo apt install python3-venv build-essential ruby-full cppcheck cscope plantuml graphviz libcairo2 fonts-noto-cjk
python3 -m venv ~/.venvs/swe
source ~/.venvs/swe/bin/activate
gem install --user-install ceedling -v 1.1.7 --no-document
export PATH="$(ruby -e 'print Gem.user_dir')/bin:$PATH"
npm install -g @mermaid-js/mermaid-cli
command -v ruby ceedling gcc gcov mmdc
ceedling version
```

apt 报 404 时先运行 `sudo apt-get update`。不用虚拟环境时，也可以用 `python3 -m pip install --user` 安装下方的 Python 依赖。

把 gem 的 bin 目录写进 `~/.bashrc`，让它排在 Windows 继承来的 `/mnt/c/Ruby.../bin` 前面：

```bash
echo 'command -v ruby >/dev/null && export PATH="$(ruby -e "print Gem.user_dir")/bin:$PATH"' >> ~/.bashrc
```

Node 用 nvm 安装时，工作台等非登录 shell 的 PATH 里没有 nvm，全局装的 `mmdc` 会因为找不到 `node` 而返回 127。可以运行 `sudo ln -sf "$(command -v node)" /usr/local/bin/node`；以后切换 node 版本后需要重新链接。WSL 能读到 Windows 字体时，不装 `fonts-noto-cjk` 也能显示中文。

每次打开新终端后重新激活虚拟环境。遇到 `/mnt/c/Ruby.../bin/ceedling` 时检查 PATH。旧版 Word 和 Visio 文件转换可另装 LibreOffice 和 poppler-utils。

## Windows（PowerShell）

使用本机 Python 3.10+、RubyInstaller、MinGW GCC/gcov、含 MISRA 插件的 cppcheck、Node.js、Java、Graphviz 和 Cairo。将需要的程序目录加到 PATH。PlantUML 可用启动器或将环境变量 `PLANTUML_JAR` 指向实际 JAR 文件。安装 Mermaid CLI 时需要可用的 Chrome 或 Puppeteer 下载的浏览器。SWDD 查询源码还需 cscope。

```powershell
py -3 -m venv "$HOME\.venvs\swe"
& "$HOME\.venvs\swe\Scripts\Activate.ps1"
gem install ceedling -v 1.1.7 --no-document
npm install -g @mermaid-js/mermaid-cli
Get-Command ruby,ceedling,gcc,gcov,mmdc
ceedling version
```

## 两端安装 Python 依赖并验证

```sh
python -m pip install -r skills/sad-generator/requirements.txt -r skills/srs-generator/requirements.txt -r skills/swdd-generator/requirements.txt -r skills/swuv/requirements.txt -r skills/swit/requirements.txt
python tools/check_swe.py
```

检查脚本使用临时目录，包含中文及空格路径的 Word 嵌图、AUTOSAR 绘图、MISRA 实际检出及插件缺失、单元测试覆盖率和双组件集成测试。可用 `python tools/check_swe.py SWE.test_swit` 单独运行一项。SWDD 保留了在未安装 mmdc 时使用 npx 的行为，首次运行可能需要联网。

对于旧工程，SWIT 的 `host --project <项目配置> yml --force` 会重新生成 project.yml 和 swit-gcovr.cfg。SWUV 使用 `gen_project_yml.py --spec <单元配置> --force` 更新。切换系统后应从干净的构建目录开始。集成覆盖率按本轮主机工程的 build/gcov 采集，`sources.root` 应包含受测组件的源码目录。

## 追溯及增量回归

在仓库根目录运行 `python tools/test_swe_contracts.py`，再运行 `python -m unittest discover -s skills/code-generator/tests`。前者覆盖 044 分配来源、SWDD 编号冻结、用例迁移、预期失效、误放行及无效版本差异。六个技能独立安装，SRS、SAD、SWDD、Code 的 trace_common.py 需要同步更新。上述检查可离线执行。实际 MISRA 检出、Ceedling 和 Word 嵌图另跑 `python tools/check_swe.py`。

已发布项目首次切换时，用已确认的 SWDD 和 cases.json 作基线，不回写历史交付物。先备份并核对存量 Unit ID 与用例映射，缺失或有歧义的关系由项目确认。SWDD 更新按入口使用 check_units.py。SWUV 保留 cases.json 的 retired 部分及 case_text.json，初次导入无指纹的条目需要逐条复核。用新构建重新采集验证证据。只读检查或矩阵任务不进行迁移。
