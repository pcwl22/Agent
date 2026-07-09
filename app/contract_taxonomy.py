"""Contract type taxonomy and inference helpers."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ContractTypeDefinition:
    code: str
    label: str
    keywords: tuple[str, ...] = ()

    def as_option(self) -> dict[str, str]:
        """Return the public option shape consumed by API clients."""
        return {"value": self.code, "label": self.label}


# 合同类型 taxonomy: 只描述领域分类(code、中文标签、判别关键词)。
# 关键词尽量取该类型的专属词(合同名里的点题词 + 特有当事人称谓/标的)，
# 避免用"违约金/保密"等通用词造成串扰。更具体的类型排在前，便于同分时靠前者优先。
CONTRACT_TYPE_DEFINITIONS: tuple[ContractTypeDefinition, ...] = (
    ContractTypeDefinition("general_commercial", "通用商务合同"),
    ContractTypeDefinition("lease", "租赁合同", ("房屋租赁", "设备租赁", "租赁", "出租", "承租", "租金", "租期", "押金")),
    ContractTypeDefinition("labor", "劳动合同", ("劳动合同", "用人单位", "劳动者", "试用期", "劳动报酬", "社会保险", "竞业限制")),
    ContractTypeDefinition("sales", "买卖合同", ("买卖合同", "销售合同", "出卖人", "买受人", "标的物", "货物所有权", "销售")),
    ContractTypeDefinition("purchase", "采购合同", ("采购合同", "采购", "供应商", "采购订单", "验收入库", "供货", "交货期")),
    ContractTypeDefinition("loan", "借款合同", ("借款合同", "借款", "贷款", "借款人", "出借人", "本金", "利息", "还款")),
    ContractTypeDefinition("guarantee", "担保合同", ("担保合同", "抵押", "质押", "抵押权", "质权", "保证人", "保证责任", "担保范围", "定金")),
    ContractTypeDefinition("factoring", "保理合同", ("保理", "应收账款", "追索权", "保理商", "债权转让")),
    ContractTypeDefinition("nda", "保密协议", ("保密协议", "保密合同", "不披露协议", "披露方", "接收方", "相互保密", "单方保密")),
    ContractTypeDefinition("license", "许可合同", ("许可合同", "授权使用", "被许可方", "许可方", "许可范围", "知识产权许可")),
    ContractTypeDefinition("technical_development", "技术开发合同", ("技术开发", "合作开发", "委托开发", "研究开发", "开发成果", "技术成果")),
    ContractTypeDefinition(
        "technical_service",
        "技术服务合同",
        (
            "技术服务", "技术咨询", "技术支持", "运维", "技术运维", "系统开发", "上线", "部署",
            "软件服务", "软件订阅", "订阅服务", "系统维护", "软件维护", "在线支持", "云服务", "云端软件", "saas",
        ),
    ),
    ContractTypeDefinition("data_processing", "数据处理合同", ("数据处理", "个人信息", "数据安全", "数据服务", "数据出境")),
    ContractTypeDefinition("property_service", "物业服务合同", ("物业服务", "前期物业", "物业费", "业主", "物业管理", "公共区域")),
    ContractTypeDefinition("warehousing", "仓储保管合同", ("仓储", "保管", "仓储费", "保管费", "储存", "入库", "出库", "仓单")),
    ContractTypeDefinition("utility", "供用电/水气热合同", ("供用电", "供电", "用电", "电费", "供水", "供气", "供热", "用电人")),
    ContractTypeDefinition("logistics", "物流运输合同", ("物流", "运输合同", "货物运输", "承运人", "配送", "运费", "托运人")),
    ContractTypeDefinition("distribution", "渠道/分销合同", ("渠道合作", "渠道", "分销", "经销", "代理销售", "推广服务", "推广")),
    ContractTypeDefinition("construction", "施工建设合同", ("施工", "建设工程", "竣工", "发包人", "承包人", "工程款", "工程质量")),
    ContractTypeDefinition("contracting", "承揽合同", ("承揽", "定作", "定作人", "承揽人", "定作物", "加工承揽")),
    ContractTypeDefinition("agency", "委托代理合同", ("委托代理", "委托合同", "代理权限", "代理事务", "受托人", "委托人", "代理人")),
    ContractTypeDefinition("intermediary", "居间/中介合同", ("居间", "中介", "居间人", "媒介", "订立合同的机会", "居间报酬")),
    ContractTypeDefinition("commission", "行纪合同", ("行纪", "行纪人", "以自己的名义", "委托物")),
    ContractTypeDefinition("partnership", "合伙合同", ("合伙合同", "合伙协议", "合伙人", "合伙企业", "合伙事务", "出资比例", "合伙财产")),
    ContractTypeDefinition("franchise", "特许经营合同", ("特许经营", "加盟", "特许人", "被特许人", "特许权使用费", "加盟费")),
    ContractTypeDefinition("investment", "投资/对赌协议", ("对赌", "投资协议", "增资", "估值", "业绩承诺", "股权回购", "投资款")),
    ContractTypeDefinition("equity_transfer", "股权转让协议", ("股权转让", "股权", "标的股权", "出资额", "股东", "转让方", "受让方")),
    ContractTypeDefinition("gift", "赠与合同", ("赠与", "赠与人", "受赠人", "无偿给予")),
    ContractTypeDefinition("cuad", "CUAD 英文评估"),
)

CONTRACT_TYPE_LABELS = {item.code: item.label for item in CONTRACT_TYPE_DEFINITIONS}
CONTRACT_TYPE_CODES = [item.code for item in CONTRACT_TYPE_DEFINITIONS]


def contract_type_options(*, include_all: bool = False) -> list[dict[str, str]]:
    """Return contract type options in canonical backend order."""
    options = [item.as_option() for item in CONTRACT_TYPE_DEFINITIONS]
    if include_all:
        return [{"value": "all", "label": "全部合同"}, *options]
    return options


def infer_contract_type(filename: str, full_text: str) -> tuple[str, str]:
    """按加权评分识别合同类型。"""
    name = filename or ""
    body = full_text[:3000]

    best = ("general_commercial", CONTRACT_TYPE_LABELS["general_commercial"], 0)
    for item in CONTRACT_TYPE_DEFINITIONS:
        if not item.keywords:
            continue
        score = 0
        for keyword in item.keywords:
            if keyword in name:
                score += 3
            elif keyword in body:
                score += 1
        if score > best[2]:
            best = (item.code, item.label, score)
    return best[0], best[1]
