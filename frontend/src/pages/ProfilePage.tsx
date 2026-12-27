import { useEffect, useState, type FormEvent } from "react";
import { errorMessage, updateProfile } from "../api/client";
import { ALLERGENS, CITIES, DIETS, type Diet } from "../api/types";
import { useAuth } from "../auth";
import { ErrorState, LoadingState, SuccessState } from "../components/Feedback";

export function ProfilePage() {
  const { profile, loading, error, setProfile, refreshProfile } = useAuth();
  const [displayName, setDisplayName] = useState("");
  const [diet, setDiet] = useState<Diet>("veg");
  const [allergens, setAllergens] = useState<string[]>([]);
  const [city, setCity] = useState("Bengaluru");
  const [budget, setBudget] = useState("");
  const [address, setAddress] = useState("");
  const [lat, setLat] = useState("");
  const [lng, setLng] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);

  useEffect(() => {
    if (!profile) {
      return;
    }
    setDisplayName(profile.display_name ?? "");
    setDiet(profile.diet);
    setAllergens(profile.allergens);
    setCity(profile.city);
    setBudget(profile.budget === null ? "" : String(profile.budget));
    setAddress(profile.address ?? "");
    setLat(profile.lat === null ? "" : String(profile.lat));
    setLng(profile.lng === null ? "" : String(profile.lng));
  }, [profile]);

  if (loading) {
    return <LoadingState label="Loading profile…" />;
  }
  if (!profile) {
    return (
      <section className="card">
        <h1>Profile</h1>
        <ErrorState message={error ?? "Profile could not be loaded."} />
        <button className="button" type="button" onClick={() => void refreshProfile()}>
          Retry
        </button>
      </section>
    );
  }

  function toggleAllergen(allergen: string) {
    setAllergens((current) =>
      current.includes(allergen) ? current.filter((item) => item !== allergen) : [...current, allergen],
    );
  }

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    setSaveError(null);
    setSaved(null);
    try {
      const next = await updateProfile({
        display_name: displayName.trim() === "" ? null : displayName.trim(),
        diet,
        allergens,
        city,
        budget: budget === "" ? null : Number(budget),
        address,
        lat: lat === "" ? null : Number(lat),
        lng: lng === "" ? null : Number(lng),
      });
      setProfile(next);
      setSaved("Profile saved.");
    } catch (caught) {
      setSaveError(errorMessage(caught));
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="card">
      <p className="eyebrow">Account</p>
      <h1>Profile</h1>
      <dl className="meta">
        <div>
          <dt>Email</dt>
          <dd>{profile.email ?? "Not set"}</dd>
        </div>
        <div>
          <dt>User id</dt>
          <dd>{profile.user_id}</dd>
        </div>
      </dl>
      <form onSubmit={onSubmit} className="stack">
        <label>
          Name
          <input
            type="text"
            autoComplete="name"
            maxLength={80}
            value={displayName}
            onChange={(event) => setDisplayName(event.target.value)}
          />
        </label>
        <label>
          Diet
          <select value={diet} onChange={(event) => setDiet(event.target.value as Diet)}>
            {DIETS.map((item) => (
              <option key={item} value={item}>
                {item}
              </option>
            ))}
          </select>
        </label>
        <fieldset>
          <legend>Allergens</legend>
          <div className="choice-grid">
            {ALLERGENS.map((allergen) => (
              <label key={allergen} className="choice">
                <input
                  type="checkbox"
                  checked={allergens.includes(allergen)}
                  onChange={() => toggleAllergen(allergen)}
                />
                {allergen}
              </label>
            ))}
          </div>
        </fieldset>
        <label>
          City
          <select value={city} onChange={(event) => setCity(event.target.value)}>
            {CITIES.map((item) => (
              <option key={item} value={item}>
                {item}
              </option>
            ))}
            {CITIES.includes(city as (typeof CITIES)[number]) ? null : <option value={city}>{city}</option>}
          </select>
        </label>
        <label>
          Budget in rupees
          <input type="number" min={0} value={budget} onChange={(event) => setBudget(event.target.value)} />
        </label>
        <p className="hint">Leaving budget empty keeps the current budget. The API ignores a null budget on update.</p>
        <label>
          Delivery address
          <input type="text" maxLength={300} value={address} onChange={(event) => setAddress(event.target.value)} />
        </label>
        <div className="split">
          <label>
            Latitude
            <input type="number" step="any" min={-90} max={90} value={lat} onChange={(event) => setLat(event.target.value)} />
          </label>
          <label>
            Longitude
            <input type="number" step="any" min={-180} max={180} value={lng} onChange={(event) => setLng(event.target.value)} />
          </label>
        </div>
        <p className="hint">If both coordinates are empty and the city changes, the API recentres on that city.</p>
        {saveError ? <ErrorState message={saveError} /> : null}
        {saved ? <SuccessState message={saved} /> : null}
        <button className="button" type="submit" disabled={saving}>
          {saving ? "Saving…" : "Save profile"}
        </button>
      </form>
    </section>
  );
}
