export type PlanStep = { id: string; text: string; status: string; note?: string; phase?: number; details?: string[] };
export type Plan = { done: number; total: number; items: PlanStep[]; title?: string; progress?: string; file?: string;
  saved?: boolean; state?: string; phase?: number; phases?: string[] };
export type PlanChange = { action: "add" | "change" | "remove"; id?: string; was?: string; text?: string; phase?: string };
export const NO_PLAN: Plan = { done: 0, total: 0, items: [] };
