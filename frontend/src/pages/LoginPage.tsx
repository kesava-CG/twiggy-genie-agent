import { useEffect, useState, type FormEvent } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router-dom";
import { errorMessage, getHealth } from "../api/client";
import { useAuth } from "../auth";
import { postAuthPath } from "../authRedirect";
import { ErrorState, LoadingState, SuccessState } from "../components/Feedback";

export function LoginPage() {
  const { profile, loading, signIn } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const destination = postAuthPath((location.state as { from?: string } | null)?.from);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [health, setHealth] = useState<string | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    getHealth()
      .then((result) => {
        if (!cancelled) {
          setHealth(result.status === "ok" ? "Commerce API is reachable." : `API status: ${result.status}`);
          setHealthError(null);
        }
      })
      .catch((caught: unknown) => {
        if (!cancelled) {
          setHealth(null);
          setHealthError(errorMessage(caught));
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  if (!loading && profile) {
    return <Navigate to={destination} replace />;
  }

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      await signIn({ email, password });
      navigate(destination);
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
        <h1>Sign in</h1>
        <p className="lede">Welcome back! Sign in to continue your food-ordering experience with Genie.</p>
        {health ? <SuccessState message={health} /> : null}
        {healthError ? <ErrorState message={healthError} /> : null}
        {!health && !healthError ? <LoadingState label="Checking the commerce API…" /> : null}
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
              autoComplete="current-password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              required
            />
          </label>
          {error ? <ErrorState message={error} /> : null}
          <button className="button" type="submit" disabled={submitting}>
            {submitting ? "Signing in…" : "Sign in"}
          </button>
        </form>
        <p>
          New here? <Link to="/register">Create an account</Link>
        </p>
        <p>
          <Link to="/">Back to welcome</Link>
        </p>
      </section>
    </div>
  );
}
