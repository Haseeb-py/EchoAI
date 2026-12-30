export type ScriptNodeType = "opening" | "discovery" | "pitch" | "objection" | "closing";
export type ScriptNode = {
  id: string;
  type: ScriptNodeType;
  goal: string;
  prompt: string;
  next_node_ids: string[];
  conversation_rules?: string[];
};

const stageHeadings: Record<string, ScriptNodeType> = {
  opening: "opening", "opening message": "opening", "opening statement": "opening", greeting: "opening",
  discovery: "discovery", qualification: "discovery", "product consultation": "pitch",
  "product introduction": "pitch", "product guidance": "pitch", pitch: "pitch",
  "objection handling": "objection", objections: "objection",
  "buying intent": "closing", "buying intent and next step": "closing",
  "human escalation": "closing", escalation: "closing", closing: "closing",
};
const globalHeadings = new Set([
  "voice response rules", "voice behavior and safety", "voice behaviour and safety",
  "conversation rules", "mandatory conversation instructions", "global instructions",
  "boundaries", "demo boundary", "objective",
]);

export function parsePlainTextNodes(content: string): ScriptNode[] | null {
  if (/^\s*[\[{]/.test(content)) return null; // malformed JSON must not become a plain-text script
  const sections: { heading: string; lines: string[] }[] = [];
  let active: { heading: string; lines: string[] } | undefined;
  for (const line of content.replace(/\r\n/g, "\n").split("\n")) {
    const header = line.trim().replace(/^#+\s*/, "").replace(/:$/, "").toLowerCase();
    if (Object.hasOwn(stageHeadings, header) || globalHeadings.has(header)) {
      active = { heading: header, lines: [] };
      sections.push(active);
    } else if (active) {
      active.lines.push(line);
    }
  }
  const rules = sections.filter(section => globalHeadings.has(section.heading))
    .map(section => section.lines.join("\n").trim()).filter(Boolean);
  const stages = sections.filter(section => Object.hasOwn(stageHeadings, section.heading))
    .map(section => ({
      type: stageHeadings[section.heading], prompt: section.lines.join("\n").trim(),
      goal: section.heading === "opening" ? "Introduce the configured campaign." : section.heading,
    })).filter(section => section.prompt);
  if (sections.length) {
    // Do not silently activate a generic opening or treat a document title as speech.
    const opening = stages.find(stage => stage.type === "opening");
    const ordered = opening ? [opening, ...stages.filter(stage => stage.type !== "opening")] : [];
    if (ordered.length < 2) return null;
    return ordered.map((stage, index) => ({
      ...stage, id: `uploaded_${index + 1}`,
      next_node_ids: index < ordered.length - 1 ? [`uploaded_${index + 2}`] : [],
      ...(index === 0 && rules.length ? { conversation_rules: rules } : {}),
    }));
  }
  // Keep legacy unstructured multi-paragraph imports supported.
  const paragraphs = content.split(/\n\s*\n+/).map(value => value.trim()).filter(Boolean);
  if (paragraphs.length < 2) return null;
  const openingIndex = paragraphs.findIndex(value => /^(?:hello|hi|good\s+(?:morning|afternoon|evening))\b/i.test(value));
  const ordered = openingIndex > 0
    ? [paragraphs[openingIndex], ...paragraphs.filter((_, index) => index !== openingIndex)]
    : paragraphs;
  return ordered.map((prompt, index) => ({
    id: `uploaded_${index + 1}`, type: index === 0 ? "opening" : index === ordered.length - 1 ? "closing" : "discovery",
    goal: prompt.split(/[.!?\n]/)[0].trim() || `Complete section ${index + 1}`,
    prompt, next_node_ids: index < ordered.length - 1 ? [`uploaded_${index + 2}`] : [],
  }));
}
