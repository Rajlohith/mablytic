import { useEffect, useState } from "react";
import { request } from "@/api/client";
import { Button } from "@/components/ui/Button";
import { useToast } from "@/context/ToastContext";
import { PREFERENCE_OPTIONS } from "@/types";

export interface AdPrefs { consent: boolean; ad_categories: string[]; disliked_categories: string[]; preferred_language?: string; content_types?: string[] }
export const EMPTY_AD_PREFS: AdPrefs = { consent: false, ad_categories: [], disliked_categories: [] };
export const saveAdPrefs = (body: AdPrefs) => request<AdPrefs>("/users/me/ad-preferences", { method: "PUT", body });

export function AdPreferenceFields({ value, onChange }: { value: AdPrefs; onChange: (v: AdPrefs) => void }) {
  const group = (key: "ad_categories" | "disliked_categories", other: "ad_categories" | "disliked_categories", label: string) => (
    <fieldset className="space-y-1">
      <legend className="font-semibold">{label}</legend>
      <div className="flex flex-wrap gap-3">
        {PREFERENCE_OPTIONS.map((o) => (
          <label key={o} className="flex items-center gap-1">
            <input type="checkbox" checked={value[key].includes(o)} onChange={(e) => onChange({
              ...value,
              [key]: e.target.checked ? [...value[key], o] : value[key].filter((x) => x !== o),
              [other]: value[other].filter((x) => x !== o),
            })} />{o}
          </label>
        ))}
      </div>
    </fieldset>
  );
  return (
    <div className="space-y-3">
      <label className="flex items-start gap-2">
        <input type="checkbox" checked={value.consent} onChange={(e) => onChange({ ...value, consent: e.target.checked })} />
        <span>Optional: use these choices to personalize my ads. Untick and save to delete them.</span>
      </label>
      {value.consent && group("ad_categories", "disliked_categories", "Ads I want to see")}
      {value.consent && group("disliked_categories", "ad_categories", "Ads I don’t want")}
      {value.consent && (
        <div className="space-y-2">
          <label className="flex items-center gap-2 font-semibold">Preferred language
            <select value={value.preferred_language ?? ""} onChange={(e) => onChange({ ...value, preferred_language: e.target.value })}>
              <option value="">No preference</option><option value="en">English</option><option value="hi">Hindi</option><option value="kn">Kannada</option>
            </select>
          </label>
          <fieldset className="flex flex-wrap gap-3">
            <legend className="font-semibold">Preferred ad formats</legend>
            {["image", "video", "gif"].map((t) => (
              <label key={t} className="flex items-center gap-1">
                <input type="checkbox" checked={value.content_types?.includes(t) ?? false} onChange={(e) => onChange({ ...value, content_types: e.target.checked ? [...(value.content_types ?? []), t] : (value.content_types ?? []).filter((x) => x !== t) })} />{t}
              </label>
            ))}
          </fieldset>
        </div>
      )}
    </div>
  );
}

export function AdPreferencesPanel() {
  const toast = useToast();
  const [value, setValue] = useState<AdPrefs | null>(null);
  useEffect(() => {
    request<AdPrefs>("/users/me/ad-preferences").then(setValue).catch(() => setValue(null));
  }, []);
  if (!value) return null;
  const save = () => saveAdPrefs(value)
    .then((v) => { setValue(v); toast.success("Ad preferences saved."); })
    .catch(() => toast.error("Couldn't save ad preferences."));
  return (
    <section className="mt-8 space-y-3">
      <AdPreferenceFields value={value} onChange={setValue} />
      <Button onClick={() => void save()}>Save ad preferences</Button>
    </section>
  );
}
