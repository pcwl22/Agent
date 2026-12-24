import type { ReviewPerspective } from "@/types";

export interface DemoContractPreset {
  id: string;
  name: string;
  filename: string;
  tag: string;
  description: string;
  recommendedPerspective: ReviewPerspective;
  content: string;
}

export const DEMO_CONTRACT_PRESETS: DemoContractPreset[] = [
  {
    id: "payment-penalty",
    name: "付款违约与高额违约金",
    filename: "payment_penalty_contract.txt",
    tag: "高风险 · 乙方视角",
    description: "含 120 天账期、35% 超额违约金及管辖权约定",
    recommendedPerspective: "party_b",
    content: `软件订阅服务协议\n\n甲方：南京北斗数据有限公司\n乙方：深圳蓝鲸软件有限公司\n\n第一条 服务内容\n乙方向甲方提供云端软件订阅服务，服务范围包括账号开通、系统维护和在线支持。\n\n第二条 价款与付款\n合同总金额为人民币伍拾万元整。甲方应在收到乙方发票后120日内支付全部费用。\n\n第三条 保密\n双方对在合作中获悉的商业秘密和机密信息承担保密义务。\n\n第四条 违约责任\n任一方逾期付款或逾期交付的，应按合同总金额的35%向守约方支付违约金。\n\n第五条 合同期限\n本协议自双方签字盖章之日起生效，有效期一年。\n\n第六条 不可抗力\n因不可抗力导致不能履行合同的，受影响方可依法部分或全部免责。\n\n第七条 争议解决\n争议由乙方所在地人民法院管辖。\n\n甲方（盖章）：                    乙方（盖章）：\n日期：                            日期：\n`,
  },
  {
    id: "missing-core",
    name: "核心条款缺失备忘录",
    filename: "missing_core_contract.txt",
    tag: "缺项 · 中立视角",
    description: "缺失违约责任、争议解决、保密义务及履行期限",
    recommendedPerspective: "neutral",
    content: `合作备忘录\n\n双方拟在未来就市场推广事项开展合作，具体事项后续另行协商确定。\n\n第一条 合作意向\n双方同意保持沟通，并在条件成熟时签署正式协议。\n\n第二条 其他\n本备忘录自签署之日起生效。\n\n签署日期：2026年7月1日\n`,
  },
  {
    id: "tech-service",
    name: "技术开发综合服务协议",
    filename: "sample_contract.txt",
    tag: "综合 · 单方解释权",
    description: "含 90 天账期、单方变更权与最终解释权条款",
    recommendedPerspective: "party_b",
    content: `技术服务合同\n\n甲方：北京星海科技有限公司\n乙方：上海云图信息技术有限公司\n\n甲乙双方经友好协商，就乙方为甲方提供软件开发技术服务事宜，达成如下协议：\n\n第一条 服务内容\n乙方负责为甲方开发一套企业级数据管理系统，具体服务范围以附件《需求说明书》为准。\n\n第二条 服务价款\n本合同服务总价款为人民币壹佰万元整（￥1,000,000.00）。甲方应在收到乙方开具的合法发票后90天内支付相应款项。\n\n第三条 违约责任\n乙方如未按期交付，每日按合同总价款的0.5%向甲方支付违约金。乙方对因本合同产生的一切损失承担全部赔偿责任。\n\n第四条 知识产权\n本项目开发过程中产生的全部知识产权及成果均归甲方所有。\n\n第五条 合同变更\n甲方有权根据业务需要随时单方变更服务内容与交付标准，乙方应无条件配合。本合同的最终解释权归甲方所有。\n\n第六条 服务期限\n本合同自双方签字盖章之日起生效，服务期限为一年。合同到期后自动续约一年，除非一方在到期前书面通知。\n\n第七条 交付要求\n乙方应在甲方提出需求后尽快完成开发并交付，具体时间另行商定。\n\n第八条 其他\n本合同一式两份，甲乙双方各执一份，具有同等法律效力。\n\n甲方（盖章）：                    乙方（盖章）：\n日期：                            日期：\n`,
  },
];

export function createPresetContractFile(preset: DemoContractPreset): File {
  return new File([preset.content], preset.filename, { type: "text/plain" });
}
