export const GUEST_WELCOME_AUDIO_URL = "/guest-welcome.wav";
export const GUEST_WELCOME_MESSAGE =
  "Hi there! I'm Genie, your AI food-ordering assistant. Create an account or sign in, and let's find something delicious!";

export interface GuestWelcomeResult {
  played: boolean;
  blocked: boolean;
}

let autoplayOutcome: GuestWelcomeResult | null = null;
let autoplayInFlight: Promise<GuestWelcomeResult> | null = null;
let activeAudio: HTMLAudioElement | null = null;
let visibleMounts = 0;
let leaveTimer: number | null = null;

async function playStaticWelcome(): Promise<GuestWelcomeResult> {
  if (typeof Audio === "undefined") {
    return { played: false, blocked: true };
  }
  stopGuestWelcomeAudio();
  const audio = new Audio(GUEST_WELCOME_AUDIO_URL);
  activeAudio = audio;
  try {
    const started = audio.play();
    if (!started || typeof started.then !== "function") {
      return { played: false, blocked: true };
    }
    await started;
    return { played: true, blocked: false };
  } catch {
    if (activeAudio === audio) {
      activeAudio = null;
    }
    return { played: false, blocked: true };
  }
}

export function stopGuestWelcomeAudio(): void {
  if (!activeAudio) {
    return;
  }
  activeAudio.pause();
  activeAudio.removeAttribute("src");
  activeAudio.load();
  activeAudio = null;
}

export function resetGuestWelcomePlayback(): void {
  if (leaveTimer !== null) {
    window.clearTimeout(leaveTimer);
    leaveTimer = null;
  }
  visibleMounts = 0;
  autoplayOutcome = null;
  autoplayInFlight = null;
  stopGuestWelcomeAudio();
}

export function retainGuestWelcomePage(): void {
  visibleMounts += 1;
  if (leaveTimer !== null) {
    window.clearTimeout(leaveTimer);
    leaveTimer = null;
  }
}

export function releaseGuestWelcomePage(): void {
  visibleMounts = Math.max(0, visibleMounts - 1);
  if (leaveTimer !== null) {
    window.clearTimeout(leaveTimer);
  }
  leaveTimer = window.setTimeout(() => {
    leaveTimer = null;
    if (visibleMounts === 0) {
      autoplayOutcome = null;
      autoplayInFlight = null;
      stopGuestWelcomeAudio();
    }
  }, 0);
}

export function attemptGuestWelcomeAutoplay(): Promise<GuestWelcomeResult> {
  if (autoplayOutcome) {
    return Promise.resolve(autoplayOutcome);
  }
  if (autoplayInFlight) {
    return autoplayInFlight;
  }
  autoplayInFlight = playStaticWelcome().then((result) => {
    autoplayOutcome = result;
    autoplayInFlight = null;
    return result;
  });
  return autoplayInFlight;
}

export function playGuestWelcomeManually(): Promise<GuestWelcomeResult> {
  return playStaticWelcome();
}
