# 真实合同数据集选择

状态：已选择

## 结论

本项目选择 **CUAD + ContractNLI + LEDGAR** 作为真实合同数据集组合。

优先级：

1. **CUAD**：主数据集，用于合同审查、条款定位、风险/关注点抽取。
2. **ContractNLI**：辅助数据集，用于验证“条款是否存在 / 是否支持某个合同假设 / 证据定位”。
3. **LEDGAR**：辅助数据集，用于条款类型分类和规则库覆盖面扩展。

## 为什么这样选

当前产品目标是“上传商务合同 → 找出风险条款/缺失条款 → 给依据和建议”。因此最需要的数据不是普通法律文本，而是真实商业合同里的条款级标注。

### 1. CUAD：主数据集

用途：

- 训练/评估条款定位。
- 将专家标注条款映射为本系统的 finding/rule/evidence。
- 扩展规则库：如 governing law、termination、assignment、change of control、liability、IP、confidentiality 等。

适配本项目：

- 最贴近“合同审查”场景。
- 有专家标注。
- 适合做端到端评估样本。

限制：

- 主要是英文合同。
- 标注偏“重要条款抽取”，不完全等同“风险判断”。
- 需要做一层标签映射，不能直接当本系统 finding 使用。

### 2. ContractNLI：证据/缺失条款辅助集

用途：

- 验证某个合同假设是否被合同支持、矛盾或未提及。
- 训练/评估“缺失条款检测”和 evidence span。

适配本项目：

- 本系统有 presence 规则，ContractNLI 的 not mentioned/entailed 很适合转成缺失检测评估。
- 可用来测试 LLM 是否能引用正确证据。

限制：

- 任务形式是 NLI，不是完整审查报告。
- 需要转换成内部 eval case。

### 3. LEDGAR：条款分类辅助集

用途：

- 条款类型分类。
- 为规则模块化提供类别分布参考。
- 可帮助自动识别“这是支付条款/保密条款/终止条款/知识产权条款”。

适配本项目：

- 数据量大。
- 来自 SEC EDGAR 合同条款。
- 适合做 clause classifier 或规则覆盖面检查。

限制：

- 只有条款类型标签，不直接给风险。
- 更适合辅助模块，不适合作为主评估。

## 不优先选择

### 公开 SEC EDGAR 原始合同

可以作为无标注扩展语料，但不作为第一阶段主数据集。

原因：

- 规模大但清洗成本高。
- 没有专家标注。
- 需要先做解析、去噪、条款切分和去重。

### 中文法律裁判/法规数据集

暂不作为合同审查主数据集。

原因：

- 多数是判决书、法规、案情，不是真实商业合同。
- 和“合同条款审查”任务距离较远。

## 接入计划

### Phase 1：CUAD 原生格式接入

目标：保留 CUAD 的 SQuAD-style JSON 原生格式，不强制转换成 `eval_set.json`。

输出：

```text
data/external/cuad/
python -m eval.cuad_eval data/external/cuad/CUAD_v1.json
```

已新增：

- `app/cuad.py`：CUAD loader / stats / flatten examples / category mapping。
- `eval/cuad_eval.py`：直接读取 CUAD JSON 的评估入口。
- `scripts/download_cuad.py`：下载官方 `data.zip` 到 `data/external/cuad/`。

当前本地已下载：

- `data/external/cuad/CUADv1.json`
- `data/external/cuad/train_separate_questions.json`
- `data/external/cuad/test.json`

这些原始数据在 `.gitignore` 中忽略，不进入版本管理。

CUAD 字段保留：

- `data[].title`
- `data[].paragraphs[].context`
- `data[].paragraphs[].qas[].id`
- `data[].paragraphs[].qas[].question`
- `data[].paragraphs[].qas[].answers[].text`
- `data[].paragraphs[].qas[].answers[].answer_start`

### Phase 2：ContractNLI 转换

目标：把 hypothesis/evidence 转为 presence 规则评估。

映射：

- entailment -> 条款存在
- not mentioned -> 缺失条款
- contradiction -> 冲突/不一致风险

### Phase 3：LEDGAR 条款分类

目标：建立条款类型分类辅助能力。

输出：

- clause type label
- rule module recommendation
- evidence search boost

## 当前推荐

先接入 **CUAD**，因为它最贴近当前产品价值，也最容易证明“合同审查 Agent 真的能审合同”。

第二步接入 **ContractNLI**，用来增强缺失条款和证据定位评估。

第三步再接入 **LEDGAR**，用于条款分类和规则库扩展。
