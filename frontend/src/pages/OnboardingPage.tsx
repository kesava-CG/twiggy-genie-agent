import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  attemptGuestWelcomeAutoplay,
  playGuestWelcomeManually,
  releaseGuestWelcomePage,
  retainGuestWelcomePage,
} from "../voice/guestWelcome";

export function OnboardingPage() {
  const [hearWelcome, setHearWelcome] = useState(false);

  useEffect(() => {
    let active = true;
    retainGuestWelcomePage();
    void attemptGuestWelcomeAutoplay().then((result) => {
      if (active && result.blocked) {
        setHearWelcome(true);
      }
    });
    return () => {
      active = false;
      releaseGuestWelcomePage();
    };
  }, []);

  async function hearGuestWelcome() {
    const result = await playGuestWelcomeManually();
    if (result.played) {
      setHearWelcome(false);
    }
  }

  return (
    <div className="auth-page">
      <section className="card auth-card onboarding-card">
        <p className="eyebrow">Twiggy Genie</p>
        <h1>Hi there! 👋</h1>
        <p className="lede">
          I&apos;m Genie, your AI food-ordering assistant. I can help you discover restaurants,
          explore menus and order food using your voice in Telugu or English.
        </p>
        <p className="lede">Let&apos;s get started!</p>
        {hearWelcome ? (
          <button className="button button-quiet onboarding-hear" type="button" onClick={() => void hearGuestWelcome()}>
            Hear Genie welcome
          </button>
        ) : null}
        <div className="onboarding-actions">
          <Link className="button" to="/register">
            Create Account
          </Link>
          <Link className="button button-quiet" to="/login">
            Sign In
          </Link>
        </div>
      </section>
    </div>
  );
}
