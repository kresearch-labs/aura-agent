<!-- Report.svelte — 7.7: findings, proven results. The receipts verifier and
audit-chain walk are the engine's own; the tab is the operator view. -->

<script lang="ts">
import { fetchApi } from "../lib/api";
let { chatId = "" }: { chatId?: string } = $props();

type Finding = {
  id?: string; title?: string; proven?: boolean; vuln_type?: string; target?: string;
  status?: string; evidence_refs?: unknown; proof?: unknown; result?: unknown; text?: unknown;
  severity?: string; card_full?: string; card_key?: string;
};

let report = $state("");
let findings = $state<Finding[]>([]);
let results = $state<Finding[]>([]);
let loadError = $state("");
let loadGeneration = 0;
let verifyGeneration = 0;

async function load() {
  const generation = ++loadGeneration;
  const sourceChat = chatId;
  try {
    const r = await fetchApi("/api/v1/report", { headers: { "X-Aura-App": "1" } });
    const d = await r.json().catch(() => ({}));
    if (generation !== loadGeneration || sourceChat !== chatId) return;
    if (!r.ok) {
      loadError = typeof d?.error === "string" ? d.error : `request failed (${r.status})`;
      findings = []; results = []; report = "";
      return;
    }
    loadError = "";
    findings = Array.isArray(d.findings) ? d.findings : [];
    results = Array.isArray(d.results) ? d.results : [];
    report = typeof d.report === "string" ? d.report : "";
  } catch (error) {
    if (generation === loadGeneration && sourceChat === chatId) {
      loadError = String(error);
      findings = []; results = []; report = "";
    }
  }
}
$effect(() => {
  void chatId;
  verifyGeneration++;
  verifying = false;
  findings = []; results = []; report = ""; loadError = ""; chainOk = null; verifyData = null; verifyError = "";
  void load();
});

const allFindings = $derived.by(() => {
  const rows = [...findings];
  const ids = new Set(rows.map((row) => row.id).filter(Boolean));
  for (const row of results) if (!row.id || !ids.has(row.id)) rows.push(row);
  return rows;
});
const proven = $derived(allFindings.filter(isProven));
const open = $derived(allFindings.filter((finding) => !isProven(finding)));

function isProven(finding: Finding): boolean {
  // Current records carry status=validated + proof. Never promote a status
  // label without proof; older data used proven=true.
  return finding.proven === true || Boolean(finding.proof);
}

function resultText(finding: Finding): string {
  return finding.title || finding.id || "result";
}

function additionalResultText(finding: Finding): string {
  for (const value of [finding.result, finding.text]) {
    if (typeof value === "string" && value && value !== resultText(finding)) return value;
  }
  return "";
}

function evidenceRefs(finding: Finding): string[] {
  return Array.isArray(finding.evidence_refs)
    ? finding.evidence_refs.filter((ref): ref is string => typeof ref === "string") : [];
}

function proofText(finding: Finding): string {
  if (!finding.proof) return "";
  return typeof finding.proof === "string" ? finding.proof : JSON.stringify(finding.proof, null, 2);
}

function chainBreaks(): Record<string, unknown>[] {
  return Array.isArray(verifyData?.breaks) ? verifyData.breaks : [];
}

let chainOk = $state<boolean | null>(null);
let verifying = $state(false);
let verifyData = $state<Record<string, unknown> | null>(null);
let verifyError = $state("");
async function verifyChain() {
  verifying = true;
  const request = ++verifyGeneration;
  const sourceChat = chatId;
  verifyError = ""; verifyData = null; chainOk = null;
  try {
    const r = await fetchApi("/api/v1/report/verify", {
      method: "POST", headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
      body: "{}" });
    const d = await r.json().catch(() => ({}));
    if (request !== verifyGeneration || sourceChat !== chatId) return;
    if (!r.ok) {
      verifyError = typeof d?.error === "string" ? d.error : `request failed (${r.status})`;
      return;
    }
    verifyData = d;
    chainOk = d.ok === true;
  } catch (error) {
    if (request === verifyGeneration && sourceChat === chatId) verifyError = String(error);
  } finally {
    if (request === verifyGeneration && sourceChat === chatId) verifying = false;
  }
}
</script>

<div class="rep">
  <div class="vfbar">
    <button class="vf" onclick={verifyChain} disabled={verifying}>
      {verifying ? "Checking…" : "Check the record wasn't changed"}</button>
    {#if chainOk !== null}<span class="mono">{chainOk ? "not changed ✓" : "it was changed"}</span>{/if}
    {#if verifyData && typeof verifyData.checked === "number"}
      <span class="mono">runs checked: {verifyData.checked}</span>
    {/if}
  </div>
  {#if verifyError}<div class="row" role="alert">{verifyError}</div>{/if}
  {#each chainBreaks() as item}
    <div class="break mono">{String(item.receipt ?? "receipt")}: {String(item.reason ?? "chain break")}</div>
  {/each}
  {#if loadError}<div class="row" role="alert">{loadError}</div>{/if}
  <div class="sec">
    <div class="lab">Proven ({proven.length})</div>
    {#each proven as f (f.id ?? resultText(f))}
      <article class="finding">
        <pre class="row result-text">✓ {resultText(f)}</pre>
        {#if f.target}<div class="sm mono">{f.target}</div>{/if}
        {#if f.vuln_type || f.severity}<div class="sm finding-meta">{[f.vuln_type, f.severity && f.severity !== "info" ? `${f.severity} importance` : ""].filter(Boolean).join(" · ")}</div>{/if}
        {#if additionalResultText(f)}<pre class="result-detail">{additionalResultText(f)}</pre>{/if}
        {#if f.proof}
          <div class="field-label">Proof</div>
          <pre class="proof mono">{proofText(f)}</pre>
        {/if}
        {#each evidenceRefs(f) as ref}<div class="sm mono evidence">seen in: {ref}</div>{/each}
        {#if f.card_full}
          <details class="canonical-card">
            <summary>Details</summary>
            <pre class="card-full mono">{f.card_full}</pre>
          </details>
        {/if}
      </article>
    {:else}
      <div class="row muted">No proven results yet. When Aura finds something, like a bug, it must show it before it lands here.</div>
    {/each}
  </div>
  <div class="sec">
    <div class="lab">Not proven yet ({open.length})</div>
    {#each open as f (f.id ?? resultText(f))}
      <article class="finding">
        <pre class="row result-text">◇ {resultText(f)}</pre>
        {#if f.target}<div class="sm mono">{f.target}</div>{/if}
        {#if f.vuln_type || f.severity}<div class="sm finding-meta">{[f.vuln_type, f.severity && f.severity !== "info" ? `${f.severity} importance` : ""].filter(Boolean).join(" · ")}</div>{/if}
        {#if additionalResultText(f)}<pre class="result-detail">{additionalResultText(f)}</pre>{/if}
        {#each evidenceRefs(f) as ref}<div class="sm mono evidence">seen in: {ref}</div>{/each}
        {#if f.card_full}
          <details class="canonical-card">
            <summary>Details</summary>
            <pre class="card-full mono">{f.card_full}</pre>
          </details>
        {/if}
      </article>
    {:else}
      <div class="row muted">nothing waiting for proof</div>
    {/each}
  </div>
  {#if report}
    <section class="sec generated-report" aria-label="generated work report">
      <details><summary class="lab">The full written report</summary>
      <pre class="report-text mono">{report}</pre></details>
    </section>
  {/if}
</div>

<style>
.rep { padding: 10px 14px; display: grid; gap: 12px; align-content: start; }
.sec { border: 1px solid var(--line); border-radius: 6px; padding: 8px 12px; }
.lab { color: var(--text); font: 600 13px/1.3 var(--display); margin-bottom: 4px; }
summary.lab { cursor: pointer; margin: 0; }
.row { font-size: 13px; color: var(--text-2); }
.finding + .finding { border-top: 1px solid var(--line); margin-top: 8px; padding-top: 8px; }
.result-text, .result-detail, .proof { white-space: pre-wrap; overflow-wrap: anywhere; }
.card-full, .report-text { white-space: pre-wrap; overflow-wrap: anywhere; overflow: auto;
  background: var(--raised); border-radius: 4px; padding: 8px; font-size: 11.5px; }
.canonical-card { margin-top: 6px; }
.canonical-card summary { color: var(--text-2); cursor: pointer; font-size: 11.5px; }
.generated-report { margin-top: 2px; }
.result-text { margin: 0 0 3px; font-family: inherit; }
.result-detail { color: var(--text-2); font-size: 12.5px; }
.proof { background: var(--raised); border-radius: 4px; padding: 6px; font-size: 11.5px;
  color: var(--text-2); overflow: auto; }
.field-label { color: var(--muted); font-size: 11px; margin-top: 5px; }
.break { color: var(--err); font-size: 12px; }
.sm { color: var(--muted); font-size: 11.5px; }
.mono { font-family: var(--mono, monospace); }
.muted { color: var(--muted); }
.vfbar { display: flex; gap: 10px; align-items: center; margin-bottom: 8px; }
.vf { background: var(--raised); border: 1px solid var(--line-strong); color: var(--text-2);
  border-radius: 4px; padding: 3px 10px; cursor: pointer; font: inherit; font-size: 12px; }
.vf:disabled { opacity: .6; }
</style>
