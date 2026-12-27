import { useState, type FormEvent } from "react";
import { Link, Navigate, useNavigate } from "react-router-dom";
import { errorMessage } from "../api/client";
import { ALLERGENS, CITIES, DIETS, type Diet } from "../api/types";
import { useAuth } from "../auth";
import { ErrorState } from "../components/Feedback";

export function RegisterPage() {
  const { profile, loading, signUp } = useAuth();
  const navigate = useNavigate();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [diet, setDiet] = useState<Diet>("veg");
  const [allergens, setAllergens] = useState<string[]>([]);
  const [city, setCity] = useState<(typeof CITIES)[number]>("Bengaluru");
  const [budget, setBudget] = useState("");
  const [address, setAddress] = useState("");
  const [lat, setLat] = useState("");
  const [lng, setLng] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!loading && profile) {
    return <Navigate to="/genie" replace />;
  }

  function toggleAllergen(allergen: string) {
    setAllergens((current) =>
      current.includes(allergen) ? current.filter((item) => item !== allergen) : [...current, allergen],
    );
  }

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      await signUp({
        email,
        password,
        display_name: displayName.trim() === "" ? null : displayName.trim(),
        diet,
        allergens,
        city,
        budget: budget === "" ? null : Number(budget),
        address: address.trim() === "" ? null : address.trim(),
        lat: lat === "" ? null : Number(lat),
        lng: lng === "" ? null : Number(lng),
      });
      navigate("/genie");
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="auth-page">
      <section className="card auth-card">
        <p className="eyebrow">Twiggy Genie</p>
        <h1>Create an account</h1>
        <p className="lede">
          Diet, allergens and city stay on your profile. The API uses them for search, cart and orders.
        </p>
        <form onSubmit={onSubmit} className="stack">
          <label>
            Email
            <input
              type="email"
              autoComplete="email"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              required
            />
          </label>
          <label>
            Password
            <input
              type="password"
              autoComplete="new-password"
              minLength={8}
              maxLength={128}
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              required
            />
          </label>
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
            <select value={city} onChange={(event) => setCity(event.target.value as (typeof CITIES)[number])}>
              {CITIES.map((item) => (
                <option key={item} value={item}>
                  {item}
                </option>
              ))}
            </select>
          </label>
          <label>
            Budget in rupees, optional
            <input
              type="number"
              min={0}
              value={budget}
              onChange={(event) => setBudget(event.target.value)}
            />
          </label>
          <label>
            Delivery address, optional
            <input
              type="text"
              maxLength={300}
              value={address}
              onChange={(event) => setAddress(event.target.value)}
            />
          </label>
          <div className="split">
            <label>
              Latitude, optional
              <input type="number" step="any" min={-90} max={90} value={lat} onChange={(event) => setLat(event.target.value)} />
            </label>
            <label>
              Longitude, optional
              <input type="number" step="any" min={-180} max={180} value={lng} onChange={(event) => setLng(event.target.value)} />
            </label>
          </div>
          <p className="hint">If coordinates are omitted, the API uses the city restaurant centroid.</p>
          {error ? <ErrorState message={error} /> : null}
          <button className="button" type="submit" disabled={submitting}>
            {submitting ? "Creating account…" : "Create account"}
          </button>
        </form>
        <p>
          Already registered? <Link to="/login">Sign in</Link>
        </p>
      </section>
    </div>
  );
}
