"""Regression tests for CUAD category coverage rules."""
from __future__ import annotations

from app.cuad import mapped_rule_ids
from app.parser import split_clauses
from app.rule_engine import RuleEngine


def _hit_rule_ids(text: str, contract_type: str = "general_commercial") -> set[str]:
    engine = RuleEngine("rules/general_commercial")
    findings = engine.run(text, split_clauses(text), contract_type=contract_type)
    return {finding.evidence.rule_id for finding in findings if finding.evidence.rule_id}


def test_cuad_category_mapping_covers_all_official_categories():
    categories = [
        "Affiliate License Licensee",
        "Affiliate License Licensor",
        "Agreement Date",
        "Anti Assignment",
        "Audit Rights",
        "Cap On Liability",
        "Change Of Control",
        "Competitive Restriction Exception",
        "Covenant Not To Sue",
        "Document Name",
        "Effective Date",
        "Exclusivity",
        "Expiration Date",
        "Governing Law",
        "Insurance",
        "IP Ownership Assignment",
        "Irrevocable Or Perpetual License",
        "Joint IP Ownership",
        "License Grant",
        "Liquidated Damages",
        "Minimum Commitment",
        "Most Favored Nation",
        "No Solicit Of Customers",
        "No Solicit Of Employees",
        "Non Compete",
        "Non Disparagement",
        "Non Transferable License",
        "Notice Period To Terminate Renewal",
        "Parties",
        "Post Termination Services",
        "Price Restrictions",
        "Renewal Term",
        "Revenue/Profit Sharing",
        "Rofr/Rofo/Rofn",
        "Source Code Escrow",
        "Termination For Convenience",
        "Third Party Beneficiary",
        "Uncapped Liability",
        "Unlimited/All You Can Eat License",
        "Volume Restriction",
        "Warranty Duration",
    ]

    unmapped = [category for category in categories if not mapped_rule_ids(category)]

    assert unmapped == []


def test_cuad_label_rules_hit_representative_english_contract_text():
    text = """
    MASTER SERVICES AGREEMENT
    This Agreement is made as of January 1, 2026 by and between Acme Inc. and Beta LLC.
    The effective date is February 1, 2026 and the term expires on December 31, 2026.
    This Agreement shall automatically renew unless either party gives written notice 30 days prior to expiration.
    This Agreement shall be governed by the laws of New York.
    Customer grants Provider a worldwide license grant, including an affiliate license to licensee affiliates and licensor affiliates.
    The license is irrevocable, perpetual, non-transferable, and includes an unlimited all-you-can-eat license.
    All intellectual property is assigned to Customer, and jointly developed IP will be jointly owned.
    Neither party may assign this Agreement without prior written consent.
    Vendor shall maintain insurance and allow Customer to audit books and records.
    A change of control requires notice, and the parties waive any covenant not to sue.
    Supplier shall meet a minimum commitment and shall not exceed volume restrictions.
    Prices include most favored nation treatment, price restrictions, and revenue sharing / profit sharing.
    Neither party shall disparage the other party after termination.
    Supplier shall provide post-termination services and source code escrow.
    No third party beneficiary is created.
    Customer has a right of first refusal, right of first offer, and right of first negotiation.
    The warranty period lasts 12 months.
    Neither party may compete, solicit customers, solicit employees, or enter into exclusive competing arrangements.
    Liability is uncapped and includes liquidated damages, but no cap on liability applies.
    Either party may terminate for convenience.
    """

    hits = _hit_rule_ids(text, contract_type="technical_service")

    expected = {
        "R-CUAD-DOCUMENT-NAME",
        "R-CUAD-PARTIES",
        "R-CUAD-AGREEMENT-DATE",
        "R-CUAD-EFFECTIVE-DATE",
        "R-CUAD-EXPIRATION-DATE",
        "R-CUAD-RENEWAL-TERM",
        "R-CUAD-NOTICE-TO-TERMINATE-RENEWAL",
        "R-CUAD-GOVERNING-LAW",
        "R-CUAD-LICENSE-GRANT",
        "R-CUAD-AFFILIATE-LICENSE-LICENSEE",
        "R-CUAD-AFFILIATE-LICENSE-LICENSOR",
        "R-CUAD-IRREVOCABLE-PERPETUAL-LICENSE",
        "R-CUAD-NON-TRANSFERABLE-LICENSE",
        "R-CUAD-UNLIMITED-ALL-YOU-CAN-EAT-LICENSE",
        "R-CUAD-IP-OWNERSHIP-ASSIGNMENT",
        "R-CUAD-JOINT-IP-OWNERSHIP",
        "R-CUAD-ANTI-ASSIGNMENT",
        "R-CUAD-INSURANCE",
        "R-CUAD-AUDIT-RIGHTS",
        "R-CUAD-CHANGE-OF-CONTROL",
        "R-CUAD-COVENANT-NOT-TO-SUE",
        "R-CUAD-MINIMUM-COMMITMENT",
        "R-CUAD-VOLUME-RESTRICTION",
        "R-CUAD-MOST-FAVORED-NATION",
        "R-CUAD-PRICE-RESTRICTIONS",
        "R-CUAD-REVENUE-PROFIT-SHARING",
        "R-CUAD-NON-DISPARAGEMENT",
        "R-CUAD-POST-TERMINATION-SERVICES",
        "R-CUAD-SOURCE-CODE-ESCROW",
        "R-CUAD-THIRD-PARTY-BENEFICIARY",
        "R-CUAD-ROFR-ROFO-ROFN",
        "R-CUAD-WARRANTY-DURATION",
        "R-CUAD-NON-COMPETE",
        "R-CUAD-NO-SOLICIT-CUSTOMERS",
        "R-CUAD-NO-SOLICIT-EMPLOYEES",
        "R-CUAD-EXCLUSIVITY",
        "R-CUAD-UNCAPPED-LIABILITY",
        "R-CUAD-LIQUIDATED-DAMAGES",
        "R-CUAD-CAP-ON-LIABILITY",
        "R-CUAD-TERMINATION-FOR-CONVENIENCE",
    }

    assert expected <= hits


def test_cuad_rules_cover_sampled_corpus_phrasings():
    text = """
    Licensee may sublicense the rights granted hereunder to its Affiliates and Subsidiaries.
    Licensor, on behalf of itself and its Affiliates, hereby grants Licensee the limited licenses.
    The prices offered shall be no less favorable than those offered to any other distributor.
    Upon termination of this Agreement, Consultant will deliver to Company all property in its possession.
    The parties shall execute an escrow agreement with a mutually acceptable Escrow Agent.
    Consultant shall be available on not more than ten days, and support is capped at twenty hours per month.
    The minimum payment shall be $300,000 per year and the MOQ means the minimum order quantity.
    Neither party shall directly or indirectly engage in a business involving a competing product.
    Neither party shall make defamatory or disparaging remarks or place the other party in a negative light.
    Each party covenants not to commence any suit or action challenging the other party's marks.
    Customer is granted an unlimited number of client access licenses and unlimited technical support calls.
    """

    hits = _hit_rule_ids(text, contract_type="technical_service")

    expected = {
        "R-CUAD-AFFILIATE-LICENSE-LICENSEE",
        "R-CUAD-AFFILIATE-LICENSE-LICENSOR",
        "R-CUAD-MOST-FAVORED-NATION",
        "R-CUAD-POST-TERMINATION-SERVICES",
        "R-CUAD-SOURCE-CODE-ESCROW",
        "R-CUAD-VOLUME-RESTRICTION",
        "R-CUAD-MINIMUM-COMMITMENT",
        "R-CUAD-NON-COMPETE",
        "R-CUAD-NON-DISPARAGEMENT",
        "R-CUAD-COVENANT-NOT-TO-SUE",
        "R-CUAD-UNLIMITED-ALL-YOU-CAN-EAT-LICENSE",
    }

    assert expected <= hits


def test_chinese_rule_enhancements_cover_matrix_gaps():
    text = """
    未经甲方事先书面同意,乙方不得转让本合同项下任何权利义务。
    如乙方发生控制权变更、股权转让、合并或重组,甲方有权解除合同。
    乙方应维持商业责任保险并按要求提交保险凭证。
    甲方有权审计乙方与本项目相关的账簿和记录。
    关联方和最终用户可作为第三方受益人直接向乙方主张权利。
    甲方取得全球、永久、不可撤销、可转许可的知识产权许可。
    乙方对所有改进成果向甲方提供免费反向许可。
    开源组件应遵守开源许可证,不得触发源代码披露义务。
    """

    hits = _hit_rule_ids(text, contract_type="technical_service")

    expected = {
        "R-PATTERN-ASSIGNMENT-CONSENT",
        "R-PATTERN-CHANGE-OF-CONTROL",
        "R-PATTERN-THIRD-PARTY-BENEFICIARY",
        "R-PATTERN-IP-LICENSE-SCOPE",
        "R-PATTERN-REVERSE-LICENSE",
    }

    assert expected <= hits


def test_chinese_presence_rules_cover_insurance_and_audit_absence():
    text = "甲方与乙方签订服务合同。合同价款为人民币十万元。双方约定保密、争议解决、违约责任和不可抗力。"

    hits = _hit_rule_ids(text, contract_type="technical_service")

    assert "R-PRESENCE-INSURANCE" in hits
    assert "R-PRESENCE-AUDIT" in hits


def test_conditional_presence_rules_skip_non_applicable_contract_types():
    text = "甲方与乙方签订标准采购合同。合同价款为人民币十万元。双方约定保密、争议解决、违约责任和不可抗力。"

    hits = _hit_rule_ids(text, contract_type="general_commercial")

    assert "R-PRESENCE-INSURANCE" not in hits
    assert "R-PRESENCE-AUDIT" not in hits
