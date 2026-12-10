export interface Persona {
  id?: number;
  name: string;
  demographics: string;
  interests: string;
  motivations: string;
  personality: string;
  behavior: string;
}
export const PERSONA_FIELDS = ["demographics", "interests", "motivations", "personality", "behavior"] as const;
export const MAX_PERSONAS = 6;
export const CRITERIA = ["clarity", "emotional_appeal", "relevance", "trustworthiness", "creativity", "cta_effectiveness"] as const;
export const CRITERION_LABEL: Record<string, string> = {
  clarity: "Clarity", emotional_appeal: "Emotional appeal", relevance: "Relevance",
  trustworthiness: "Trustworthiness", creativity: "Creativity", cta_effectiveness: "CTA effectiveness",
};

export interface AdSummary { id: number; title: string; content: string; call_to_action: string; category: string }
export interface Verdict {
  persona_id: number; scores: Record<string, number>; explanation: string;
  strengths: string[]; weaknesses: string[]; overall: number;
}
export interface AdResult { ad: AdSummary; personas: Verdict[]; scores: Record<string, number>; overall: number }
export interface Comparison {
  persona_winners: Record<string, "A" | "B" | "tie">;
  differences_a_minus_b: Record<string, number>;
  recommended: "A" | "B" | "tie";
  ai?: { recommended: "A" | "B" | "tie"; reasoning: string } | null;
}
export interface Report {
  id: number; created_at?: string;
  personas: (Persona & { id: number })[];
  ads: AdResult[];
  comparison?: Comparison;
}
export interface Improvement { title: string; content: string; call_to_action: string; rationale?: string }

export const blankPersona = (): Persona => ({ name: "", demographics: "", interests: "", motivations: "", personality: "", behavior: "" });
export const SYNTHETIC_NOTE =
  "Synthetic AI evaluation. These scores are simulated by Gemini from fictional personas. They are not real user behaviour, campaign performance or statistically validated outcomes.";
