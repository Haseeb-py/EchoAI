"use client";

import { ChangeEvent, ReactNode, useEffect, useMemo, useRef, useState } from "react";
import {
  Bot,
  CheckCircle2,
  FileText,
  Flame,
  Gauge,
  Megaphone,
  PenLine,
  Plus,
  Radio,
  ShieldCheck,
  Trash2,
  UploadCloud,
} from "lucide-react";
import { AdminHeader, AdminSidebar } from "@/components/admin/AdminNavigation";
import { Button } from "@/components/ui/Button";
import { Badge, Card, ProgressBar } from "@/components/ui/ui-components";
import { apiDelete, apiGet, apiPost, apiPut } from "@/lib/api-client";
import { getStoredAuthToken } from "@/lib/auth";
import CampaignSuggestions from "@/components/admin/CampaignSuggestions";
import Link from "next/link";

const CAMPAIGN_DRAFT_KEY = "echoai_campaign_draft";

type CampaignDraft = {
  id?: string;
  name: string;
  product: string;
  audience: string;
  goal: string;
  status?: string;
  persona?: string;
  scriptName?: string;
  scriptText?: string;
  updatedAt?: string;
};

type PersonaColor = "primary" | "secondary" | "tertiary";

type CampaignRecord = {
  id: string;
  name: string;
  product: string;
  audience: string;
  goal?: string;
  context?: string;
  status: string;
  script_id?: string | null;
  persona_id?: string | null;
};

type ScriptRecord = {
  id: string;
  title: string;
  summary: string;
  content: string;
  is_active: boolean;
};

type PersonaRecord = {
  id: string;
  name: string;
  tone: string;
  description: string;
  is_active: boolean;
};

const personas: Array<{ name: string; tone: string; color: PersonaColor; posture: string }> = [
  {
    name: "Professional",
    tone: "Clear, measured, enterprise-safe",
    color: "primary",
    posture: "Confident, calm, conversion-aware",
  },
  {
    name: "Friendly",
    tone: "Warm, conversational, rapport-first",
    color: "secondary",
    posture: "Warm, helpful, relationship-aware",
  },
  {
    name: "Empathetic",
    tone: "Calm, reassuring, objection-aware",
    color: "tertiary",
    posture: "Patient, supportive, trust-aware",
  },
];

const fallbackDraft: CampaignDraft = {
  name: "",
  product: "",
  audience: "",
  goal: "",
  status: "Draft",
};

const SCRIPT_MIN_LENGTH = 50;

const defaultScriptText =
  "Introduce yourself and the campaign purpose, ask permission to continue, and listen to the customer's needs.\n\nUse only approved campaign information to answer questions. If an exact detail is unavailable, offer supervisor assistance rather than guessing.\n\nAgree on an appropriate next step without promising messages or actions that have not been arranged.";

type ScriptNodeType = "opening" | "discovery" | "pitch" | "objection" | "closing";

type ScriptNode = {
  id: string;
  type: ScriptNodeType;
  goal: string;
  prompt: string;
  next_node_ids: string[];
};

type ObjectionRecord = { id: string; node_id: string | null; category: string; trigger_terms: string[]; approved_response: string };

const nodeTypes: ScriptNodeType[] = ["opening", "discovery", "pitch", "objection", "closing"];

const defaultNodes: ScriptNode[] = [
  { id: "opening", type: "opening", goal: "Introduce the call and request permission to continue.", prompt: "Introduce EchoAI clearly and ask whether this is a good time for a brief conversation.", next_node_ids: ["discovery"] },
  { id: "discovery", type: "discovery", goal: "Understand the prospect's current process and pain points.", prompt: "Ask one concise question about the current support or sales workflow.", next_node_ids: ["pitch"] },
  { id: "pitch", type: "pitch", goal: "Connect the product value to the need identified.", prompt: "Explain the relevant benefit using only approved campaign knowledge.", next_node_ids: ["closing"] },
  { id: "closing", type: "closing", goal: "Confirm the agreed next action.", prompt: "Ask for the next step, such as a follow-up meeting or permission to send details.", next_node_ids: [] },
];

function parseNodes(content: string): ScriptNode[] | null {
  try {
    const parsed = JSON.parse(content) as { nodes?: ScriptNode[] } | ScriptNode[];
    const nodes = Array.isArray(parsed) ? parsed : parsed.nodes;
    if (!Array.isArray(nodes) || !nodes.every((node) => node.id && node.type && node.goal && node.prompt)) return null;
    return nodes;
  } catch {
    return null;
  }
}

function parsePlainTextNodes(content: string): ScriptNode[] | null {
  // A .txt upload used to leave the old default BPO nodes in place. Preserve
  // the author's sections as prompts instead of silently saving those defaults.
  const sections = content.split(/\n\s*\n+/).map((value) => value.trim()).filter(Boolean);
  if (sections.length < 2) return null;
  const spokenOpening = sections.findIndex((section) => /^(?:hello|hi|good\s+(?:morning|afternoon|evening))\b/i.test(section.replace(/^#+\s*/, "").trim()));
  return sections.map((prompt, index) => ({
    id: `uploaded_${index + 1}`,
    type: index === (spokenOpening >= 0 ? spokenOpening : 0) ? "opening" : index === sections.length - 1 ? "closing" : "discovery",
    goal: prompt.split(/[.!?\n]/)[0].trim() || `Complete uploaded section ${index + 1}`,
    prompt,
    next_node_ids: index < sections.length - 1 ? [`uploaded_${index + 2}`] : [],
  }));
}

function serializeNodes(nodes: ScriptNode[]) {
  const orderedNodes = nodes.map((node, index) => ({
    ...node,
    next_node_ids: index < nodes.length - 1 ? [nodes[index + 1].id] : [],
  }));
  return JSON.stringify({ nodes: orderedNodes }, null, 2);
}

function formatStatus(status: string | undefined) {
  if (!status) {
    return "Draft";
  }

  return status.charAt(0).toUpperCase() + status.slice(1);
}

function FieldBlock({
  label,
  value,
  onChange,
  lines = 1,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  lines?: number;
}) {
  const inputClass =
    "w-full rounded-[13px] border border-white/[0.08] bg-[#191c28] px-4 py-3 text-[13px] leading-6 text-white/84 outline-none transition-colors placeholder:text-white/28 focus:border-[#b9b7ff]/40";

  return (
    <label className="block">
      <span className="mb-2 block text-[10px] font-semibold uppercase tracking-[0.16em] text-white/42">{label}</span>
      {lines > 1 ? (
        <textarea
          value={value}
          onChange={(event) => onChange(event.target.value)}
          rows={lines}
          className={`${inputClass} min-h-[104px] resize-none`}
          placeholder={`Enter ${label.toLowerCase()}`}
        />
      ) : (
        <input
          value={value}
          onChange={(event) => onChange(event.target.value)}
          className={inputClass}
          placeholder={`Enter ${label.toLowerCase()}`}
        />
      )}
    </label>
  );
}

function SectionHeader({
  icon,
  eyebrow,
  title,
  action,
}: {
  icon: ReactNode;
  eyebrow: string;
  title: string;
  action?: ReactNode;
}) {
  return (
    <div className="mb-5 flex items-start justify-between gap-4">
      <div className="flex items-start gap-3">
        <span className="grid h-10 w-10 place-items-center rounded-[12px] border border-white/10 bg-white/[0.04] text-[#c9ccff]">
          {icon}
        </span>
        <div>
          <div className="text-[9px] font-semibold uppercase tracking-[0.2em] text-white/36">{eyebrow}</div>
          <h2 className="mt-1 font-headline text-[24px] font-semibold leading-tight tracking-[-0.03em] text-white">
            {title}
          </h2>
        </div>
      </div>
      {action}
    </div>
  );
}

export default function ScriptPersonaSetup() {
  const uploadInputRef = useRef<HTMLInputElement>(null);
  const [campaignId, setCampaignId] = useState<string | null>(null);
  const [scriptId, setScriptId] = useState<string | null>(null);
  const [personaId, setPersonaId] = useState<string | null>(null);
  const [assignedAgentCount, setAssignedAgentCount] = useState<number | null>(null);
  const [campaignName, setCampaignName] = useState(fallbackDraft.name);
  const [productName, setProductName] = useState(fallbackDraft.product);
  const [campaignGoal, setCampaignGoal] = useState(fallbackDraft.goal);
  const [targetSegment, setTargetSegment] = useState(fallbackDraft.audience);
  const [selectedPersona, setSelectedPersona] = useState("Professional");
  const [scriptName, setScriptName] = useState("enterprise_outbound_v2.txt");
  const [scriptText, setScriptText] = useState(defaultScriptText);
  const [nodes, setNodes] = useState<ScriptNode[]>(defaultNodes);
  const [status, setStatus] = useState("Draft");
  const [feedback, setFeedback] = useState("Campaign setup is editable. Changes sync with the backend when you save.");
  const [saving, setSaving] = useState(false);
  const [generationInstructions, setGenerationInstructions] = useState("");
  const [generating, setGenerating] = useState(false);
  const [objections, setObjections] = useState<ObjectionRecord[]>([]);
  const [objectionCategory, setObjectionCategory] = useState("Price");
  const [objectionTerms, setObjectionTerms] = useState("price, expensive");
  const [objectionResponse, setObjectionResponse] = useState("");
  const [objectionPrompt, setObjectionPrompt] = useState("");
  const [suggestingObjection, setSuggestingObjection] = useState(false);
  const [objectionSuggestion, setObjectionSuggestion] = useState<{ category: string; trigger_terms: string[]; response: string } | null>(null);

  useEffect(() => {
    const storedDraft = localStorage.getItem(CAMPAIGN_DRAFT_KEY);
    if (!storedDraft) {
      return;
    }

    try {
      const parsed = JSON.parse(storedDraft) as Partial<CampaignDraft>;
      setCampaignId(parsed.id || null);
      setCampaignName(parsed.name || fallbackDraft.name);
      setProductName(parsed.product || fallbackDraft.product);
      setCampaignGoal(parsed.goal || fallbackDraft.goal);
      setTargetSegment(parsed.audience || fallbackDraft.audience);
      setSelectedPersona(parsed.persona || "Professional");
      setScriptName(parsed.scriptName || "enterprise_outbound_v2.txt");
      setScriptText(parsed.scriptText || defaultScriptText);
      setStatus(parsed.status || "Draft");
    } catch {
      setFeedback("Saved draft could not be loaded, so M7 is using the default campaign setup.");
    }
  }, []);

  useEffect(() => {
    if (!campaignId) {
      return;
    }

    let cancelled = false;

    async function loadCampaign() {
      try {
        const token = getStoredAuthToken();
        const campaign = await apiGet<CampaignRecord>(`/api/admin/campaigns/${campaignId}`, token);
        if (cancelled) {
          return;
        }

        setCampaignName(campaign.name || fallbackDraft.name);
        setProductName(campaign.product || fallbackDraft.product);
        setTargetSegment(campaign.audience || fallbackDraft.audience);
        setCampaignGoal(campaign.goal || campaign.context || fallbackDraft.goal);
        setStatus(formatStatus(campaign.status));
        setScriptId(campaign.script_id || null);
        setPersonaId(campaign.persona_id || null);
        const assignment = await apiGet<{ agent_count: number }>(`/api/admin/campaigns/${campaignId}/assignments`, token);
        if (!cancelled) setAssignedAgentCount(assignment.agent_count);

        if (campaign.script_id) {
          const script = await apiGet<ScriptRecord>(`/api/admin/scripts/${campaign.script_id}`, token);
          if (!cancelled) {
            setScriptName(script.title || "enterprise_outbound_v2.txt");
            setScriptText(script.content || defaultScriptText);
            setNodes(parseNodes(script.content) || defaultNodes);
            const entries = await apiGet<ObjectionRecord[]>(`/api/admin/scripts/${campaign.script_id}/objections`, token);
            if (!cancelled) setObjections(entries);
          }
        }

        if (campaign.persona_id) {
          const persona = await apiGet<PersonaRecord>(`/api/admin/personas/${campaign.persona_id}`, token);
          if (!cancelled) {
            setSelectedPersona(persona.name || "Professional");
          }
        }
      } catch (fetchError) {
        if (!cancelled) {
          setFeedback(fetchError instanceof Error ? fetchError.message : "Unable to load campaign from backend.");
        }
      }
    }

    loadCampaign();
    return () => {
      cancelled = true;
    };
  }, [campaignId]);

  const selectedPersonaConfig = personas.find((persona) => persona.name === selectedPersona) || personas[0];
  const scriptLength = serializeNodes(nodes).length;
  const scriptLengthReady = nodes.length >= 2 && nodes.every((node) => node.id.trim() && node.goal.trim() && node.prompt.trim());
  const hasScript = Boolean(scriptName.trim() && scriptLengthReady);
  const hasPersona = Boolean(selectedPersona.trim());
  const hasContext = Boolean(productName.trim() && campaignGoal.trim() && targetSegment.trim());
  const canActivate = hasScript && hasPersona && hasContext && (assignedAgentCount ?? 0) > 0;
  const configurationLocked = ["Active", "Completed", "Archived"].includes(status);
  const configurationLockMessage = status === "Active"
    ? "This campaign is live. Pause it from Campaigns before changing its script, persona, objection guidance, or context."
    : "This campaign is retained as read-only history. Create a new draft for a revised configuration.";

  const readiness = [
    { label: "Script assigned", value: hasScript ? scriptName : `Add at least ${SCRIPT_MIN_LENGTH} characters`, done: hasScript },
    { label: "Persona selected", value: hasPersona ? selectedPersona : "Select an AI persona", done: hasPersona },
    { label: "Campaign context", value: hasContext ? productName : "Complete product, goal, and audience", done: hasContext },
    { label: "Agent assigned", value: assignedAgentCount ? `${assignedAgentCount} active agent(s)` : "Assign an agent in Leads & CRM", done: (assignedAgentCount ?? 0) > 0 },
    { label: "Activation gate", value: canActivate ? "Ready for agent launch" : "Finish required setup first", done: canActivate },
  ];

  const readinessScore = Math.round((readiness.filter((item) => item.done).length / readiness.length) * 100);

  const scriptSections = useMemo(
    () => nodes.map((node, index) => ({ index, title: node.type, status: node.prompt.trim() ? "Ready" : "Missing", progress: node.prompt.trim() ? 100 : 20 })),
    [nodes]
  );

  const saveDraftLocal = (nextStatus = status) => {
    localStorage.setItem(
      CAMPAIGN_DRAFT_KEY,
      JSON.stringify({
        id: campaignId || undefined,
        name: campaignName.trim() || fallbackDraft.name,
        product: productName.trim(),
        audience: targetSegment.trim(),
        goal: campaignGoal.trim(),
        status: nextStatus,
        persona: selectedPersona,
        scriptName,
        scriptText,
        updatedAt: new Date().toISOString(),
      })
    );
  };

  const getPersonaSeed = () => personas.find((persona) => persona.name === selectedPersona) || personas[0];

  const updateNode = (index: number, field: keyof ScriptNode, value: string) => {
    setNodes((current) => current.map((node, nodeIndex) => {
      if (nodeIndex !== index) return node;
      if (field === "type") return { ...node, type: value as ScriptNodeType };
      return { ...node, [field]: value };
    }));
  };

  const addNode = () => {
    const id = `node_${nodes.length + 1}`;
    setNodes((current) => [...current, { id, type: "objection", goal: "Handle a likely objection.", prompt: "Acknowledge the concern, use approved knowledge, and ask one clarifying question.", next_node_ids: [] }]);
  };

  const generateScript = async () => {
    if (!campaignId || !generationInstructions.trim() || configurationLocked) return;
    if (!window.confirm("Generate a draft and replace the script currently in the editor? Saved scripts won't change until you save.")) return;
    try {
      setGenerating(true);
      const result = await apiPost<{ nodes: ScriptNode[] }>("/api/admin/scripts/generate", {
        campaign_id: campaignId, instructions: generationInstructions.trim(),
      }, getStoredAuthToken());
      setNodes(result.nodes);
      setScriptName(`${campaignName.trim() || "Campaign"} generated draft`);
      setFeedback("AI draft loaded into the editor. Review all claims, edit it, and save before activation.");
    } catch (error) {
      setFeedback(error instanceof Error ? error.message : "Unable to generate script.");
    } finally {
      setGenerating(false);
    }
  };

  const addObjection = async () => {
    if (configurationLocked) {
      setFeedback(configurationLockMessage);
      return;
    }
    if (!scriptId || !objectionCategory.trim() || !objectionResponse.trim()) {
      setFeedback("Save the script first, then enter an objection category and approved response.");
      return;
    }
    try {
      const created = await apiPost<ObjectionRecord>(`/api/admin/scripts/${scriptId}/objections`, {
        node_id: nodes.find((node) => node.type === "objection")?.id || null,
        category: objectionCategory.trim(),
        trigger_terms: objectionTerms.split(",").map((term) => term.trim()).filter(Boolean),
        approved_response: objectionResponse.trim(),
      }, getStoredAuthToken());
      setObjections((current) => [created, ...current]);
      setObjectionResponse("");
      setFeedback(`${created.category} objection guidance saved for live calls.`);
    } catch (error) {
      setFeedback(error instanceof Error ? error.message : "Unable to save objection guidance.");
    }
  };

  const suggestObjection = async () => {
    if (!objectionPrompt.trim() || configurationLocked) return;
    try {
      setSuggestingObjection(true);
      const result = await apiPost<{ category: string; trigger_terms: string[]; response: string }>("/api/admin/scripts/suggest", {
        kind: "objection", campaign_name: campaignName, product: productName, audience: targetSegment,
        goal: campaignGoal, instructions: objectionPrompt.trim(),
      }, getStoredAuthToken());
      setObjectionSuggestion(result);
      setFeedback("Objection suggestion is ready for review; it has not been saved.");
    } catch (error) {
      setFeedback(error instanceof Error ? error.message : "Unable to suggest objection guidance.");
    } finally { setSuggestingObjection(false); }
  };

  const deleteObjection = async (entry: ObjectionRecord) => {
    if (configurationLocked || !scriptId) return;
    try {
      await apiDelete(`/api/admin/scripts/${scriptId}/objections/${entry.id}`, getStoredAuthToken());
      setObjections((current) => current.filter((item) => item.id !== entry.id));
      setFeedback(`${entry.category} objection guidance removed.`);
    } catch (error) {
      setFeedback(error instanceof Error ? error.message : "Unable to remove objection guidance.");
    }
  };

  const removeNode = (index: number) => {
    setNodes((current) => current.filter((_, nodeIndex) => nodeIndex !== index));
  };

  const upsertScript = async (token: string | null) => {
    if (!token) {
      throw new Error("Authentication required.");
    }

    if (!scriptLengthReady) {
      throw new Error(`Script content must be at least ${SCRIPT_MIN_LENGTH} characters.`);
    }

    const summary = campaignGoal.trim() || nodes[0]?.goal || "Campaign script";

    if (scriptId) {
      const existing = await apiGet<ScriptRecord>(`/api/admin/scripts/${scriptId}`, token);
      const content = serializeNodes(nodes);
      const changes: Partial<ScriptRecord> = {};
      if (existing.title !== scriptName) changes.title = scriptName;
      if (existing.summary !== summary) changes.summary = summary;
      if (JSON.stringify(parseNodes(existing.content)) !== JSON.stringify(parseNodes(content))) changes.content = content;
      if (!existing.is_active) changes.is_active = true;
      if (!Object.keys(changes).length) return existing.id;
      const updated = await apiPut<ScriptRecord>(
        `/api/admin/scripts/${scriptId}`,
        changes,
        token
      );
      return updated.id;
    }

    const created = await apiPost<ScriptRecord>(
      "/api/admin/scripts",
      {
        title: scriptName,
        summary,
        content: serializeNodes(nodes),
        is_active: true,
      },
      token
    );
    setScriptId(created.id);
    return created.id;
  };

  const upsertPersona = async (token: string | null) => {
    if (!token) {
      throw new Error("Authentication required.");
    }

    const seed = getPersonaSeed();

    if (personaId) {
      const existing = await apiGet<PersonaRecord>(`/api/admin/personas/${personaId}`, token);
      const changes: Partial<PersonaRecord> = {};
      if (existing.name !== seed.name) changes.name = seed.name;
      if (existing.tone !== seed.tone) changes.tone = seed.tone;
      if (existing.description !== seed.posture) changes.description = seed.posture;
      if (!existing.is_active) changes.is_active = true;
      if (!Object.keys(changes).length) return existing.id;
      const updated = await apiPut<PersonaRecord>(
        `/api/admin/personas/${personaId}`,
        changes,
        token
      );
      return updated.id;
    }

    const created = await apiPost<PersonaRecord>(
      "/api/admin/personas",
      {
        name: seed.name,
        tone: seed.tone,
        description: seed.posture,
        is_active: true,
      },
      token
    );
    setPersonaId(created.id);
    return created.id;
  };

  const updateCampaign = async (token: string | null) => {
    if (!token) {
      throw new Error("Authentication required.");
    }
    if (!campaignId) {
      throw new Error("Campaign is missing. Create a campaign first.");
    }

    const scriptRef = hasScript ? await upsertScript(token) : null;
    const personaRef = await upsertPersona(token);

    const updated = await apiPut<CampaignRecord>(
      `/api/admin/campaigns/${campaignId}`,
      {
        name: campaignName.trim() || fallbackDraft.name,
        product: productName.trim(),
        audience: targetSegment.trim(),
        goal: campaignGoal.trim(),
        context: campaignGoal.trim(),
        script_id: scriptRef,
        persona_id: personaRef,
      },
      token
    );

    setStatus(formatStatus(updated.status));
    saveDraftLocal(formatStatus(updated.status));
  };

  const handleFileUpload = (event: ChangeEvent<HTMLInputElement>) => {
    if (configurationLocked) {
      setFeedback(configurationLockMessage);
      return;
    }
    const file = event.target.files?.[0];
    if (!file) {
      return;
    }

    setScriptName(file.name);
    const reader = new FileReader();
    reader.onload = () => {
      const fileText = typeof reader.result === "string" ? reader.result : "";
      setScriptText(fileText);
       const uploadedNodes = parseNodes(fileText) || parsePlainTextNodes(fileText);
      if (uploadedNodes) setNodes(uploadedNodes);
      setFeedback(fileText.trim().length > 0 ? `${file.name} loaded into the script editor.` : "Uploaded script is empty. Add content before saving.");
    };
    reader.readAsText(file);
  };

  const moveToDraft = async () => {
    if (configurationLocked) {
      setFeedback(configurationLockMessage);
      return;
    }
    try {
      setSaving(true);
      const token = getStoredAuthToken();
      await updateCampaign(token);
      setFeedback("Campaign setup saved. You can safely continue editing node details.");
    } catch (saveError) {
      setFeedback(saveError instanceof Error ? saveError.message : "Unable to save draft.");
      saveDraftLocal();
    } finally {
      setSaving(false);
    }
  };

  const activateCampaign = async () => {
    if (configurationLocked) {
      setFeedback(configurationLockMessage);
      return;
    }
    if (!canActivate) {
      setFeedback("Activation requires a script, persona, campaign context, and an assigned active agent.");
      return;
    }

    try {
      setSaving(true);
      const token = getStoredAuthToken();
      await updateCampaign(token);
      if (campaignId) {
        const activated = await apiPost<CampaignRecord>(`/api/admin/campaigns/${campaignId}/activate`, undefined, token);
        setStatus(formatStatus(activated.status));
        saveDraftLocal(formatStatus(activated.status));
      }
      setFeedback("Campaign activated and synced to the backend.");
    } catch (saveError) {
      setFeedback(saveError instanceof Error ? saveError.message : "Unable to activate campaign.");
      saveDraftLocal();
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="min-h-screen overflow-x-hidden bg-[#080A13] text-white">
      <div className="flex min-h-screen bg-[radial-gradient(circle_at_24%_12%,rgba(118,107,255,0.14),transparent_34%),radial-gradient(circle_at_88%_20%,rgba(242,167,250,0.08),transparent_30%),#0D0F1A]">
        <AdminSidebar activeKey="setup" />

        <main className="flex-1">
          <AdminHeader
            contextLabel="Script Setup"
            primaryActionLabel="Back to Campaigns"
            primaryActionHref="/admin/campaigns"
            showInviteAction={false}
          />

          <section className="px-5 pb-8 pt-5 md:px-6">
            <div className="mb-5 flex flex-wrap items-start justify-between gap-4">
              <div>
                <div className="text-[11px] font-semibold uppercase tracking-[0.22em] text-white/42">
                  Admin Configuration / Mockup M7
                </div>
                <h1 className="mt-2 max-w-[760px] font-headline text-[50px] font-semibold leading-[0.98] tracking-[-0.04em] text-white">
                  Script & Persona Setup
                </h1>
                <p className="mt-4 max-w-[720px] text-[14px] leading-7 text-white/56">
                  Configure the campaign script, AI tone, and activation context before agents can launch AI-managed call sessions.
                </p>
                <p className="mt-3 max-w-[720px] rounded-[12px] border border-white/[0.06] bg-white/[0.025] px-4 py-3 text-[12px] leading-5 text-white/54" aria-live="polite">
                  {feedback}
                </p>
                {!assignedAgentCount && <p className="mt-2 text-sm text-[#f8dc9b]">Assign this campaign to an active agent in <Link href="/admin/leads" className="underline">Leads &amp; CRM</Link>, then return to setup.</p>}
                {configurationLocked ? <p className="mt-3 max-w-[720px] rounded-[12px] border border-[#f6c56f]/18 bg-[#2a2317] px-4 py-3 text-[12px] leading-5 text-[#f8dc9b]">{configurationLockMessage}</p> : null}
              </div>

              <div className="flex flex-wrap items-center gap-3">
                <Button
                  type="button"
                  variant="outlined"
                  size="md"
                  onClick={moveToDraft}
                  disabled={configurationLocked || saving}
                  className="!rounded-[10px] !border-white/15 !bg-white/[0.03] !text-[13px] !font-semibold !tracking-[0.08em]"
                >
                  Move to Draft
                </Button>
                <Button
                  type="button"
                  size="md"
                  disabled={!canActivate || saving || configurationLocked}
                  onClick={activateCampaign}
                  className="!rounded-[10px] !bg-[#b9b7ff] !text-[13px] !font-semibold !tracking-[0.08em] !text-[#20264b]"
                  leftIcon={<Radio size={15} strokeWidth={2.2} aria-hidden="true" />}
                >
                  {status === "Active" ? "Campaign Active" : "Activate Campaign"}
                </Button>
              </div>
            </div>

            <fieldset disabled={configurationLocked} className="min-w-0 disabled:opacity-60">
            <div className="grid grid-cols-1 gap-4 xl:grid-cols-[1.16fr_0.84fr]">
              <Card className="!rounded-[18px] !border-white/[0.06] !bg-[#111420] !p-5">
                <SectionHeader
                  icon={<UploadCloud size={18} strokeWidth={2.1} aria-hidden="true" />}
                  eyebrow="Step 01"
                  title="Upload and manage sales scripts"
                  action={
                    <>
                      <input ref={uploadInputRef} type="file" accept=".txt,.md" className="hidden" onChange={handleFileUpload} />
                      <Button
                        type="button"
                        variant="outlined"
                        size="sm"
                        onClick={() => uploadInputRef.current?.click()}
                        className="!h-9 !rounded-[10px] !text-[11px] !uppercase !tracking-[0.12em]"
                      >
                        Upload Script
                      </Button>
                    </>
                  }
                />
                <div className="mb-4 rounded-[12px] border border-[#f6c56f]/18 bg-[#2a2317] px-4 py-2 text-[12px] text-[#f6c56f]">
                  Script content must be at least {SCRIPT_MIN_LENGTH} characters.
                </div>

                <details className="mb-4 rounded-[12px] border border-white/10 bg-white/[0.025] p-4 text-sm">
                  <summary className="cursor-pointer font-semibold">Preview universal script format</summary>
                  <p className="mt-2 text-white/60">Example of the node format used by the editor. Replace placeholders and review each goal and instruction. The active campaign supplies its own context and persona.</p>
                  <pre className="mt-3 whitespace-pre-wrap text-xs leading-6 text-white/75">{`{\n  "nodes": [\n    {"id":"opening", "type":"opening",\n     "goal":"Introduce the organization and purpose.",\n     "prompt":"Introduce yourself as [agent name], calling for [organization] about [purpose]. Ask if it is a good time.",\n     "next_node_ids":["discovery"]},\n    {"id":"discovery", "type":"discovery",\n     "goal":"Understand the customer's needs.",\n     "prompt":"Ask about [relevant need]. Listen and address questions or objections using approved guidance.",\n     "next_node_ids":["closing"]},\n    {"id":"closing", "type":"closing",\n     "goal":"Agree on an appropriate next step.",\n     "prompt":"Offer [next step] if appropriate; respect a refusal and end politely.",\n     "next_node_ids":[]}\n  ]\n}`}</pre>
                </details>
                <div className="mb-4 rounded-[12px] border border-white/10 bg-white/[0.025] p-4">
                  <label className="block text-sm font-semibold" htmlFor="script-generation">Generate a draft for {campaignName}</label>
                  <p className="mt-1 text-xs text-white/55">Describe the style and what the conversation should cover. Campaign details and your instructions are sent to the configured AI provider; review the result before saving.</p>
                  <textarea id="script-generation" value={generationInstructions} onChange={(event) => setGenerationInstructions(event.target.value)} maxLength={1000} rows={3} placeholder="For example: friendly admissions guidance, ask about the student's program of interest" className="mt-3 w-full rounded-[10px] border border-white/10 bg-[#191c28] p-3 text-sm text-white" />
                  <Button type="button" variant="outlined" size="sm" disabled={generating || !campaignId || !generationInstructions.trim()} onClick={() => void generateScript()} className="mt-2 !h-9 !rounded-[10px] !text-[11px]">{generating ? "Generating…" : "Generate AI draft"}</Button>
                </div>

                <div className="grid gap-4 lg:grid-cols-[0.9fr_1.1fr]">
                  <div className="rounded-[16px] border border-dashed border-[#8f92ff]/28 bg-[#171a28] p-5">
                    <div className="flex items-center gap-3">
                      <span className="grid h-12 w-12 place-items-center rounded-[14px] border border-[#8f92ff]/22 bg-[#777dff]/12 text-[#cfd2ff]">
                        <FileText size={20} strokeWidth={2.1} aria-hidden="true" />
                      </span>
                      <div>
                        <div className="break-all text-[16px] font-semibold text-white">{scriptName || "No script selected"}</div>
                        <div className="mt-1 text-[11px] uppercase tracking-[0.13em] text-white/38">
                          Ordered node flow / {scriptSections.length} nodes
                        </div>
                      </div>
                    </div>

                    <div className="mt-6 space-y-4">
                      {scriptSections.map((section) => (
                        <div key={`${section.title}-${section.index}`} className="rounded-[13px] border border-white/[0.06] bg-white/[0.025] p-3">
                          <div className="mb-2 flex items-center justify-between">
                            <span className="text-[13px] font-medium text-white/86">{section.title}</span>
                            <span className="text-[10px] uppercase tracking-[0.12em] text-white/38">{section.status}</span>
                          </div>
                          <ProgressBar value={section.progress} color={section.progress > 80 ? "primary" : section.progress > 60 ? "secondary" : "tertiary"} />
                        </div>
                      ))}
                    </div>
                  </div>

                  <div className="rounded-[16px] border border-white/[0.06] bg-[#151824] p-5">
                    <div className="mb-4 flex items-center justify-between">
                      <div className="text-[10px] font-semibold uppercase tracking-[0.18em] text-white/40">Script Editor Preview</div>
                      <Badge color={hasScript ? "success" : scriptLength > 0 ? "tertiary" : "neutral"} className="!text-[10px] !uppercase !tracking-[0.1em]">
                        {hasScript ? "Ready" : scriptLength > 0 ? "Too short" : "Empty"}
                      </Badge>
                    </div>
                    {!hasScript && scriptLength > 0 ? (
                      <div className="mb-3 rounded-[12px] border border-[#f6c56f]/20 bg-[#2a2317] px-3 py-2 text-[11px] text-[#f6c56f]">
                        Script needs at least {SCRIPT_MIN_LENGTH} characters. Currently {scriptLength}.
                      </div>
                    ) : null}
                    <div className="max-h-[430px] space-y-3 overflow-y-auto pr-1">
                      {nodes.map((node, index) => (
                        <div key={`${node.id}-${index}`} className="rounded-[14px] border border-white/[0.06] bg-[#111420] p-3">
                          <div className="mb-3 flex items-center justify-between gap-2">
                            <span className="text-[10px] font-semibold uppercase tracking-[0.16em] text-white/42">Node {index + 1}</span>
                            <button type="button" onClick={() => removeNode(index)} disabled={nodes.length <= 2} className="text-white/40 hover:text-red-200 disabled:opacity-30" aria-label={`Remove node ${index + 1}`}>
                              <Trash2 size={14} strokeWidth={2.1} aria-hidden="true" />
                            </button>
                          </div>
                          <div className="grid grid-cols-2 gap-2">
                            <input value={node.id} onChange={(event) => updateNode(index, "id", event.target.value)} aria-label={`Node ${index + 1} identifier`} className="rounded-[9px] border border-white/[0.08] bg-[#151824] px-2.5 py-2 text-[11px] text-white outline-none focus:border-[#b9b7ff]/36" />
                            <select value={node.type} onChange={(event) => updateNode(index, "type", event.target.value)} aria-label={`Node ${index + 1} type`} className="rounded-[9px] border border-white/[0.08] bg-[#151824] px-2.5 py-2 text-[11px] text-white outline-none focus:border-[#b9b7ff]/36">
                              {nodeTypes.map((type) => <option key={type} value={type}>{type}</option>)}
                            </select>
                          </div>
                          <input value={node.goal} onChange={(event) => updateNode(index, "goal", event.target.value)} aria-label={`Node ${index + 1} goal`} placeholder="Node goal" className="mt-2 w-full rounded-[9px] border border-white/[0.08] bg-[#151824] px-2.5 py-2 text-[11px] text-white outline-none focus:border-[#b9b7ff]/36" />
                          <textarea value={node.prompt} onChange={(event) => updateNode(index, "prompt", event.target.value)} aria-label={`Node ${index + 1} prompt`} placeholder="LLM instruction for this node" rows={3} className="mt-2 w-full resize-none rounded-[9px] border border-white/[0.08] bg-[#151824] px-2.5 py-2 text-[11px] leading-5 text-white outline-none focus:border-[#b9b7ff]/36" />
                        </div>
                      ))}
                    </div>
                    <Button type="button" variant="outlined" size="sm" onClick={addNode} className="mt-3 !h-9 !w-full !rounded-[10px] !text-[10px] !uppercase !tracking-[0.12em]" leftIcon={<Plus size={14} strokeWidth={2.1} aria-hidden="true" />}>
                      Add Script Node
                    </Button>
                  </div>
                </div>
              </Card>

              <Card className="!rounded-[18px] !border-white/[0.06] !bg-[#111420] !p-5">
                <SectionHeader icon={<ShieldCheck size={18} strokeWidth={2.1} aria-hidden="true" />} eyebrow="Grounding" title="Approved objection responses" />
                <div className="mb-4 rounded-xl border border-[#b9b7ff]/20 bg-[#191b2b] p-3">
                  <label className="block text-xs font-semibold">Suggest objection guidance<textarea value={objectionPrompt} onChange={event => setObjectionPrompt(event.target.value)} maxLength={1000} rows={2} placeholder="Describe the concern and any verified facts the response may use" className="mt-2 w-full rounded-lg border border-white/10 bg-[#151824] p-3 font-normal text-white" /></label>
                  <p className="mt-1 text-xs text-white/55">Campaign context and your instructions are sent to the AI provider. Verify every factual claim before approving; generation may incur charges.</p>
                  <button type="button" disabled={suggestingObjection || !objectionPrompt.trim()} onClick={() => void suggestObjection()} className="mt-2 rounded-lg border border-white/20 px-3 py-2 text-xs disabled:opacity-40">{suggestingObjection ? "Generating…" : "Suggest response"}</button>
                  {objectionSuggestion && <div className="mt-3 text-xs text-white/75"><p><strong>{objectionSuggestion.category}</strong> · {objectionSuggestion.trigger_terms.join(", ")}</p><p className="mt-1">{objectionSuggestion.response}</p><button type="button" onClick={() => { setObjectionCategory(objectionSuggestion.category); setObjectionTerms(objectionSuggestion.trigger_terms.join(", ")); setObjectionResponse(objectionSuggestion.response); setObjectionSuggestion(null); }} className="mt-2 rounded-lg bg-[#b9b7ff] px-3 py-2 text-xs text-[#20264b]">Apply to fields</button></div>}
                </div>
                <div className="grid gap-2 md:grid-cols-2">
                  <input value={objectionCategory} onChange={(event) => setObjectionCategory(event.target.value)} placeholder="Category, e.g. Price" className="rounded-[10px] border border-white/[0.08] bg-[#191c28] px-3 py-2.5 text-[12px] text-white outline-none" />
                  <input value={objectionTerms} onChange={(event) => setObjectionTerms(event.target.value)} placeholder="Trigger terms, comma separated" className="rounded-[10px] border border-white/[0.08] bg-[#191c28] px-3 py-2.5 text-[12px] text-white outline-none" />
                </div>
                <textarea value={objectionResponse} onChange={(event) => setObjectionResponse(event.target.value)} rows={3} placeholder="Approved factual response the LLM may use" className="mt-2 w-full resize-none rounded-[10px] border border-white/[0.08] bg-[#191c28] px-3 py-2.5 text-[12px] leading-5 text-white outline-none" />
                <Button type="button" variant="outlined" size="sm" onClick={addObjection} className="mt-2 !h-9 !rounded-[10px] !text-[10px] !uppercase !tracking-[0.12em]">Save objection guidance</Button>
                <div className="mt-4 space-y-2">{objections.map((entry) => <div key={entry.id} className="rounded-[11px] border border-white/[0.06] bg-white/[0.02] p-3"><div className="flex items-start justify-between gap-3"><div className="text-[12px] font-semibold text-white">{entry.category}</div>{!configurationLocked ? <button type="button" onClick={() => void deleteObjection(entry)} className="text-[10px] font-semibold uppercase tracking-[0.1em] text-[#f8b4b4] hover:text-[#fecaca]">Remove</button> : null}</div><div className="mt-1 text-[11px] text-white/48">{entry.trigger_terms.join(", ") || "No trigger terms"}</div><div className="mt-2 text-[12px] leading-5 text-white/68">{entry.approved_response}</div></div>)}{!objections.length ? <div className="text-[12px] text-white/44">No approved objection guidance saved yet.</div> : null}</div>
              </Card>

              <Card className="!rounded-[18px] !border-white/[0.06] !bg-[#111420] !p-5">
                <SectionHeader
                  icon={<Bot size={18} strokeWidth={2.1} aria-hidden="true" />}
                  eyebrow="Step 02"
                  title="Select AI persona"
                />

                <div className="space-y-3">
                  {personas.map((persona) => {
                    const isActive = selectedPersona === persona.name;

                    return (
                      <button
                        key={persona.name}
                        type="button"
                        onClick={() => {
                          setSelectedPersona(persona.name);
                          setFeedback(`${persona.name} persona selected for this campaign.`);
                        }}
                        className={[
                          "flex w-full items-center justify-between rounded-[15px] border px-4 py-4 text-left transition-all",
                          isActive
                            ? "border-[#8f92ff]/35 bg-[#282d4a] shadow-[0_0_18px_rgba(143,146,255,0.16)]"
                            : "border-white/[0.06] bg-white/[0.025] hover:border-white/[0.12] hover:bg-white/[0.04]",
                        ].join(" ")}
                      >
                        <span>
                          <span className="block text-[16px] font-semibold text-white">{persona.name}</span>
                          <span className="mt-1 block text-[12px] text-white/48">{persona.tone}</span>
                        </span>
                        <Badge color={persona.color} className="!text-[10px] !uppercase !tracking-[0.1em]">
                          {isActive ? "Active" : "Option"}
                        </Badge>
                      </button>
                    );
                  })}
                </div>

                <div className="mt-5 rounded-[16px] border border-white/[0.06] bg-[radial-gradient(circle_at_80%_20%,rgba(122,211,216,0.16),transparent_40%),#151824] p-4">
                  <div className="flex items-center gap-2 text-[10px] font-semibold uppercase tracking-[0.16em] text-white/42">
                    <Radio size={14} strokeWidth={2.1} aria-hidden="true" />
                    Voice posture
                  </div>
                  <div className="mt-3 text-[28px] font-semibold leading-none tracking-[-0.03em] text-[#d9dcff]">
                    {selectedPersonaConfig.posture}
                  </div>
                  <p className="mt-3 text-[12px] leading-6 text-white/50">
                    Persona tone is applied per campaign and used by the AI during discovery and objection handling.
                  </p>
                </div>
              </Card>
            </div>

            <div className="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-[0.92fr_1.08fr_0.78fr]">
              <Card className="!rounded-[18px] !border-white/[0.06] !bg-[#111420] !p-5">
                <SectionHeader
                  icon={<Megaphone size={18} strokeWidth={2.1} aria-hidden="true" />}
                  eyebrow="Step 03"
                  title="Campaign context"
                />
                <div className="mb-4"><CampaignSuggestions campaign={{ name: campaignName, product: productName, audience: targetSegment, goal: campaignGoal }} onApply={(value) => { setCampaignName(value.name); setProductName(value.product); setTargetSegment(value.audience); setCampaignGoal(value.goal); }} /></div>

                <div className="space-y-4">
                  <FieldBlock label="Product Name" value={productName} onChange={setProductName} />
                  <FieldBlock label="Campaign Goal" value={campaignGoal} onChange={setCampaignGoal} lines={2} />
                  <FieldBlock label="Target Segment" value={targetSegment} onChange={setTargetSegment} lines={2} />
                </div>
              </Card>

              <Card className="!rounded-[18px] !border-white/[0.06] !bg-[#111420] !p-5">
                <SectionHeader
                  icon={<PenLine size={18} strokeWidth={2.1} aria-hidden="true" />}
                  eyebrow="Step 04"
                  title="Assign script to campaign"
                  action={<Badge color={hasScript ? "success" : "neutral"} className="!text-[10px] !uppercase !tracking-[0.1em]">{hasScript ? "1 Script Linked" : "No Script"}</Badge>}
                />

                <div className="grid gap-4 md:grid-cols-2">
                  <div className="rounded-[16px] border border-white/[0.06] bg-[#151824] p-4">
                    <div className="text-[10px] font-semibold uppercase tracking-[0.16em] text-white/40">Selected Campaign</div>
                    <div className="mt-3 font-headline text-[32px] font-semibold leading-tight tracking-[-0.04em] text-white">
                      {campaignName}
                    </div>
                    <div className="mt-4 flex flex-wrap gap-2">
                      <Badge color="primary">{selectedPersona} Persona</Badge>
                      <Badge color="secondary">Outbound</Badge>
                      <Badge color="neutral">English Only</Badge>
                    </div>
                  </div>

                  <div className="rounded-[16px] border border-white/[0.06] bg-[#151824] p-4">
                    <div className="text-[10px] font-semibold uppercase tracking-[0.16em] text-white/40">Linked Script</div>
                    <div className="mt-3 flex items-start gap-3">
                      <span className="grid h-10 w-10 shrink-0 place-items-center rounded-[11px] bg-[#b9b7ff]/14 text-[#d6d8ff]">
                        <FileText size={17} strokeWidth={2.1} aria-hidden="true" />
                      </span>
                      <div className="min-w-0 flex-1">
                        <div className="break-all text-[15px] font-semibold leading-6 text-white">
                          {scriptName || "No script linked yet"}
                        </div>
                        <div className="mt-1 text-[12px] leading-5 text-white/45">
                          Opening, discovery, price objection, and trust objection sections
                        </div>
                      </div>
                    </div>
                    <Button
                      type="button"
                      variant="outlined"
                      size="sm"
                      onClick={() => uploadInputRef.current?.click()}
                      className="mt-6 !h-9 !rounded-[10px] !text-[11px] !uppercase !tracking-[0.12em]"
                    >
                      Select Different Script
                    </Button>
                  </div>
                </div>
              </Card>

              <Card className="!rounded-[18px] !border-[#8f92ff]/16 !bg-[radial-gradient(circle_at_80%_18%,rgba(185,183,255,0.16),transparent_44%),#111420] !p-5">
                <SectionHeader
                  icon={<ShieldCheck size={18} strokeWidth={2.1} aria-hidden="true" />}
                  eyebrow="Activation Gate"
                  title="Launch readiness"
                />

                <div className="space-y-3">
                  {readiness.map((item) => (
                    <div key={item.label} className="flex items-start gap-3 rounded-[13px] border border-white/[0.06] bg-white/[0.025] p-3">
                      <span className={item.done ? "text-[#a7f3c4]" : "text-[#f6c56f]"}>
                        {item.done ? (
                          <CheckCircle2 size={16} strokeWidth={2.2} aria-hidden="true" />
                        ) : (
                          <Flame size={16} strokeWidth={2.2} aria-hidden="true" />
                        )}
                      </span>
                      <span>
                        <span className="block text-[12px] font-semibold uppercase tracking-[0.12em] text-white/44">{item.label}</span>
                        <span className="mt-0.5 block text-[13px] text-white/78">{item.value}</span>
                      </span>
                    </div>
                  ))}
                </div>

                <div className="mt-5 rounded-[15px] border border-[#f6c56f]/18 bg-[#f6c56f]/8 p-4">
                  <div className="flex items-center gap-2 text-[10px] font-semibold uppercase tracking-[0.16em] text-[#f8dc9b]">
                    <Gauge size={14} strokeWidth={2.1} aria-hidden="true" />
                    Readiness score
                  </div>
                  <div className="mt-2 text-[42px] font-semibold leading-none tracking-[-0.04em] text-white">{readinessScore}%</div>
                  <p className="mt-2 text-[12px] leading-5 text-white/50">
                    {canActivate ? "Everything required is ready for activation." : "Complete each required setup block to unlock activation."}
                  </p>
                </div>
              </Card>
            </div>
            </fieldset>
          </section>
        </main>
      </div>
    </div>
  );
}
