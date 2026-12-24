import type { ReviewReport } from "@/types";

export function pdfFilename(report: Pick<ReviewReport, "contract_name">): string {
  const raw = report.contract_name?.trim() || "contract_review";
  const clean = raw.replace(/[\/\\:*?"<>|\x00-\x1f]/g, "_");
  return clean.toLowerCase().endsWith(".pdf") ? clean : `${clean}.pdf`;
}

export function modifiedContractFilename(report: Pick<ReviewReport, "contract_name">): string {
  const raw = report.contract_name?.trim() || "contract";
  const clean = raw.replace(/[\/\\:*?"<>|\x00-\x1f]/g, "_").replace(/\.[^.]+$/, "");
  return `${clean}-修改稿.docx`;
}
