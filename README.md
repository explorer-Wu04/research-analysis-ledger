# Research Analysis Ledger · 科研多步骤数据分析

从科研观测表到可回算的报告。主结果可按引用编号查到原始行，跨表可核对同值记录出现次数。Agent 从 [SKILL.md](SKILL.md) 开始。版本 1.0.0，面向内存可容纳的静态表，不连接外部服务。

## 在本地复跑

Python 3.10+。依赖来自 PyPI，SQLite 与 csv 来自标准库。用现有科学 Python 环境或在独立环境运行下列命令。只读文本和 SQLite 可省略 Excel 引擎。Harbor 优先使用预装库，无需联网。测试环境为 Python 3.12.7、pandas 2.2.2、NumPy 1.26.4、SciPy 1.13.1、Matplotlib 3.9.2。每次执行记录实装版本。

~~~sh
python -m pip install -r requirements.txt
python ledger.py scan --root example
python ledger.py run --root example --plan example/plan.json --out demo-out
python example/finish.py demo-out
python ledger.py check --out demo-out
python selftest.py
~~~

重复运行请用新的空目录。完整重算时用输出中的 ledger.py、plan.json、snapshot 作为代码、计划与 --root，再执行同版收尾脚本。输入源只读，输出含副本与行级信息，仅向获准接收原始材料者交付。CSV 中的文本需按文本导入，避免表格软件执行公式。

## 示例，非正式案例

[10 行自建记录](example/measurements.csv) 的 id 是带前导零的独立样本标识，batch 为批次，reading 为克，temp 为摄氏温度。第 4 条是第 3 条的重复抄录。按[计划](example/plan.json)换算为 mg，剔除这条副本和 3 条缺少必要值的记录。保留原始记录 1、2、3、5、6、7。以下为示意输出节选。

~~~json
{"case_id":"demo","status":"partial","mean_mg":4000.0}
~~~

组 A、B 的均值分别为 2000 和 6000 mg。第 9 条的 bad 无法解释，保留警告。每组仅 3 个样本，Welch 仅作方法演示。示例收尾脚本只用于本例，新案例要用实际契约重新映射。

## 计划字典

所有文件路径相对 --root。用精确列名，rename 后的参数用新名，compare_raw 用源名。json 中布尔值为 true/false。

|键|含义与缺省行为|
|---|---|
|file, question, case_id|主输入相对路径、实际问题、案例标识。优先取输入根 case.json 的 case_id|
|evidence, rationale|需复制的字典等相对路径列表，及规则出处、口径、选择依据。case.json 和 task.md 位于输入根时自动保留|
|encoding, sep, skiprows, names|文本默认 utf-8-sig，TSV 用制表符，其余用逗号。跳过开头指定条数后读表头，给 names 则首条为数据。空行记空记录，宽度不齐报错|
|sheet, sql, params|Excel 默认第一个工作表，xlsx 用 openpyxl，xls 用 xlrd。SQLite 主表用带确定顺序的 SELECT 和参数，列别名须唯一|
|rename, numeric, group, key|原名到新名的对象、非空连续字段列表、可选单个分组字段、可选唯一键字段列表。键冲突或空键标记复核|
|missing, missing_by_field|默认仅空字符串和原生空值。逐列数组优先于全局数组，精确匹配。保留有意义的 0 与类别 NA。未指定的非数值和非有限数转空并记录|
|scale, units, recode|数值列到乘数、最终单位、类别列到旧值与新值映射。只做显式转换，不隐式修剪。非线性换算另写脚本|
|dedup, bounds, impute, required|默认保留。dedup 为真仅去原始整行完全相同的后续副本。bounds 各列闭区间外置空。按列选择 mean 或 median 全局填补。最后排除 required 列表中任一为空的行|
|test, pairs|可省略。test 对所有 numeric 做同类独立组比较。pairs 为二元数组列表，分别算 Pearson、Spearman 和有效 n|
|plots, labels|每个列名生成分组箱线散点或无组直方图，每个二元数组按 x、y 生成散点，分组着色。默认首个数值列。labels 映射为显示名。类别过多改用分面或附表|
|queries|只读 SQL 对象数组，可给 params。compare_raw 为与原表同名且同口径的字段列表，保持重数、忽略排序，数值按十进制比，文本精确比。浮点近似应另按有依据的容差逐键比|

可将以下片段合入有真实对应数据库的计划。先 scan 查表，再用实际字段改写。不可直接在示例目录运行此片段。

~~~json
{"queries":[
  {"file":"observations.db","sql":"SELECT id,batch,reading,temp FROM obs ORDER BY id","compare_raw":["id","batch","reading","temp"]},
  {"file":"observations.db","sql":"SELECT batch,COUNT(*) AS total,COUNT(reading) AS present FROM obs WHERE batch<>? GROUP BY batch ORDER BY batch","params":[""]}
]}
~~~

## 方法与证据

1. snapshot 文件与 SHA-256 保留原貌。raw.csv 是解码后表，不替代原件。_row 为去掉表头及 skiprows 后从 1 起的记录号，SQL 为有序结果号，非物理行号。保留主键便于逆查。数据库应为已落盘的静态快照，活动 WAL、加密库和远程库需先获取可验证导出。
2. stages.json 按导入、类型与单位、重复、范围、有效总体、标记记录分布。changes.csv 每项含 _row、字段、规则、动作和前后值，行级事件可无字段。clean.csv 保留未用字段。全局线性四分位距外延 1.5 倍，只标记，零 IQR 时所有偏离值都需复核。若有分组差异，另检组内阈值。填补会压低方差，不将填补视为新增独立观测。
3. summary.csv 和 statistics.json 按变量有效值统计，整体包含空组，组内不含。样本标准差分母 n−1，均值区间为双侧 95% t 区间，独立且均值近似正态才解释。小样本、偏态或依赖数据改用与设计匹配的区间。成员编号见 members.json，S 对应摘要，C 对应相关。n 不足、常量导致未定义的量不填零。
4. 两组独立均值用 welch，按首次出现组的次序作前减后。独立、近似正态、方差可比时用 anova 并报告 η²。独立秩比较可用 kruskal，分布形状不同时不解读为中位数差。Shapiro 与中位数中心 Levene 仅作诊断。组检验与相关检验分两个检验族，对各族有效 p 采用 Holm 校正。预先界定检验族，必要时依题目重算。不要自动检验配对、重复测量或聚类数据。
5. figureN.png 与同名 CSV 对应。箱线图须线至界内最远点，所有点可见，横向抖动种子 42。直方图另存边界与频数。查询保留 SQL、参数、表结构、结果、异常及差集。每个连接限定只读和约 20 秒执行时间。失败查 queries.json，核对字段、引号、权限和路径。仅执行已审查的本地查询。
6. run.json 记录阶段、耗时、版本与计算结果。report.md 为数值报告底稿。result.json 初始为部分结果，按 SKILL.md 完成收尾与解释。可写 bindings.json 如 `{"mean_mg":["summary",0,"mean"]}`，表示最终字段必须等于计算路径的值，左侧支持点分对象键。check 重新读取源摘要、核对保留行与排除行守恒、成员、均值、中位数、标准差、图表行和值及绑定，最后重建 checksums.json。它不裁决科学方法或契约语义，需另查摘要以外的自定义结果。

## 维护与验证

修改任一规则后同步更新计划、说明和版本，运行 selftest.py。自测以临时文件生成数据库，检查已知均值、重复重数、数据库差异、异常分支、数值篡改与绘图一致性。脚本失败返回非零，先看 run.json 的 failure 阶段。缺依赖时可用标准库 csv、statistics、sqlite3 完成可核实的子任务，记录未执行项。问题反馈请附最小脱敏输入、计划及版本。
