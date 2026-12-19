"use client";

import { useState } from "react";
import { apiPost } from "@/lib/api-client";
import { getStoredAuthToken } from "@/lib/auth";

export type CampaignSuggestion = { name: string; product: string; audience: string; goal: string };

export default function CampaignSuggestions({ campaign, onApply }: { campaign: CampaignSuggestion; onApply: (value: CampaignSuggestion) => void }) {
  const [instructions, setInstructions] = useState("");
  const [suggestion, setSuggestion] = useState<CampaignSuggestion | null>(null);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  async function generate() {
    if (!instructions.trim()) return;
    setBusy(true);
    setMessage("");
    try {
      const result = await apiPost<CampaignSuggestion>("/api/admin/scripts/suggest", {
        kind: "campaign", campaign_name: campaign.name, product: campaign.product,
        audience: campaign.audience, goal: campaign.goal, instructions: instructions.trim(),
      }, getStoredAuthToken());
      setSuggestion(result);
      setMessage("Review the suggestion, then choose Apply. Nothing has been saved.");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Could not generate suggestions.");
    } finally { setBusy(false); }
  }

  return <div className="rounded-xl border border-[#b9b7ff]/20 bg-[#191b2b] p-4">
    <label className="block text-sm font-semibold">AI campaign suggestions
      <textarea value={instructions} onChange={event => setInstructions(event.target.value)} maxLength={1000} rows={2}
        placeholder="Describe the campaign, for example: university admissions for prospective students"
        className="mt-2 w-full rounded-lg border border-white/15 bg-[#151824] p-3 text-sm font-normal text-white" />
    </label>
    <p className="mt-1 text-xs text-white/55">Your current campaign details and instructions are sent to the configured AI provider and may incur charges. Review all suggestions.</p>
    <button type="button" onClick={() => void generate()} disabled={busy || !instructions.trim()} className="mt-3 rounded-lg border border-white/20 px-3 py-2 text-xs disabled:opacity-40">{busy ? "Generating…" : "Suggest campaign values"}</button>
    {message && <p role="status" className="mt-2 text-xs text-white/70">{message}</p>}
    {suggestion && <div className="mt-3 space-y-1 text-xs text-white/75">
      <p><strong>Name:</strong> {suggestion.name}</p><p><strong>Product:</strong> {suggestion.product}</p><p><strong>Audience:</strong> {suggestion.audience}</p><p><strong>Goal:</strong> {suggestion.goal}</p>
      <button type="button" onClick={() => { onApply(suggestion); setSuggestion(null); setMessage("Suggestions applied to the form. Edit and save when ready."); }} className="mt-2 rounded-lg bg-[#b9b7ff] px-3 py-2 text-xs text-[#20264b]">Apply suggestions</button>
    </div>}
  </div>;
}
