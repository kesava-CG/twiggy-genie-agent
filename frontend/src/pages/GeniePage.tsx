import { useEffect, useRef, useState, type FormEvent } from "react";
import {
  ApiError,
  chatWithGenie,
  genieErrorMessage,
  getGenieConversation,
  newIdempotencyKey,
  speakGenie,
  transcribeGenie,
} from "../api/client";
import type { GenieChatResponse, VoiceSpeakLanguage } from "../api/types";
import { ErrorState, LoadingState, SuccessState, normalizeInrText } from "../components/Feedback";
import { clearConversationId, readConversationId, writeConversationId } from "../session";
import { replySpeechLanguage, speechLanguage, typedLanguage } from "../voice/language";
import { audioUrlFromBase64, playAudioResponse, playAudioUrl, stopPlayback } from "../voice/playback";
import { VoiceCaptureError, createVoiceRecorder, type VoiceRecorder } from "../voice/recorder";
import { MAX_RECORDING_SECONDS } from "../voice/wav";
import {
  blobToBase64,
  fetchWelcomeAudioOnce,
  fetchWelcomeOnce,
  markWelcomeShown,
  storedWelcome,
} from "../voice/welcome";

const STATE_COPY: Record<GenieChatResponse["state"], string> = {
  collecting: "Genie is collecting what you want.",
  awaiting_clarification: "Genie needs a clarification before continuing.",
  awaiting_confirmation: "Reply yes only if you want Genie to place the previewed order.",
  awaiting_reconfirmation: "This total needs another explicit yes before Genie can place it.",
  ordered: "Genie placed an order in this conversation.",
};

type VoicePhase = "idle" | "recording" | "transcribing" | "chatting" | "speaking";

interface VoiceTurn {
  transcript: string;
  language: VoiceSpeakLanguage;
  key: string;
  chatComplete: boolean;
  conversationId: string | null;
}

function formatElapsed(seconds: number): string {
  const whole = Math.max(0, Math.floor(seconds));
  const minutes = Math.floor(whole / 60);
  const rest = whole % 60;
  return `${minutes}:${rest.toString().padStart(2, "0")}`;
}

export function GeniePage() {
  const [draft, setDraft] = useState("");
  const [conversation, setConversation] = useState<GenieChatResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pendingKey, setPendingKey] = useState<string | null>(null);
  const [pendingMessage, setPendingMessage] = useState<string | null>(null);
  const [greeting, setGreeting] = useState<string | null>(null);
  const [welcomeUrl, setWelcomeUrl] = useState<string | null>(null);
  const [welcomePlayback, setWelcomePlayback] = useState<"idle" | "playing" | "played" | "blocked">("idle");
  const [phase, setPhase] = useState<VoicePhase>("idle");
  const [elapsed, setElapsed] = useState(0);
  const [voiceTurn, setVoiceTurn] = useState<VoiceTurn | null>(null);
  const [playbackUrl, setPlaybackUrl] = useState<string | null>(null);
  const [replyPlayback, setReplyPlayback] = useState<"idle" | "playing" | "played" | "blocked">("idle");
  const [voiceError, setVoiceError] = useState<string | null>(null);
  const [micRetry, setMicRetry] = useState(false);

  const recorderRef = useRef<VoiceRecorder | null>(null);
  const phaseRef = useRef<VoicePhase>("idle");
  const voiceTurnRef = useRef<VoiceTurn | null>(null);
  const startedAtRef = useRef(0);
  const elapsedTimerRef = useRef<number | null>(null);
  const finishingRef = useRef(false);
  const pointerTalkRef = useRef(false);
  const playbackUrlRef = useRef<string | null>(null);
  const welcomeUrlRef = useRef<string | null>(null);
  const speakAbortRef = useRef<AbortController | null>(null);
  const speakTurnRef = useRef(0);

  function setVoicePhase(next: VoicePhase) {
    phaseRef.current = next;
    setPhase(next);
  }

  function rememberVoiceTurn(next: VoiceTurn | null) {
    voiceTurnRef.current = next;
    setVoiceTurn(next);
  }

  function replaceUrl(current: string | null, next: string | null, holder: { current: string | null }) {
    if (current) {
      URL.revokeObjectURL(current);
    }
    holder.current = next;
    return next;
  }

  function stopElapsedTimer() {
    if (elapsedTimerRef.current !== null) {
      window.clearInterval(elapsedTimerRef.current);
      elapsedTimerRef.current = null;
    }
  }

  const busy = phase !== "idle" || loading;

  useEffect(() => {
    const conversationId = readConversationId();
    if (!conversationId) {
      return;
    }
    let cancelled = false;
    setLoading(true);
    getGenieConversation(conversationId)
      .then((response) => {
        if (cancelled) {
          return;
        }
        writeConversationId(response.conversation_id);
        setConversation(response);
      })
      .catch((caught: unknown) => {
        if (cancelled) {
          return;
        }
        if (caught instanceof ApiError && caught.status === 404) {
          clearConversationId();
          setConversation(null);
          return;
        }
        setError(genieErrorMessage(caught));
      })
      .finally(() => {
        if (!cancelled) {
          setLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    let active = true;
    const existing = storedWelcome();
    if (existing) {
      setGreeting(existing.greeting);
      if (existing.audio_base64) {
        const url = audioUrlFromBase64(existing.audio_base64, existing.content_type);
        setWelcomeUrl(replaceUrl(welcomeUrlRef.current, url, welcomeUrlRef));
        setWelcomePlayback("blocked");
      }
      return;
    }

    async function playStoredWelcome(greetingText: string, audioBase64: string, contentType: string) {
      setGreeting(greetingText);
      markWelcomeShown(greetingText, audioBase64, contentType);
      if (!audioBase64) {
        return;
      }
      const url = audioUrlFromBase64(audioBase64, contentType);
      setWelcomeUrl(replaceUrl(welcomeUrlRef.current, url, welcomeUrlRef));
      setWelcomePlayback("playing");
      const played = await playAudioUrl(url);
      if (!active || played.cancelled) {
        return;
      }
      setWelcomePlayback(played.played ? "played" : "blocked");
    }

    async function playWavFallback() {
      const response = await fetchWelcomeOnce();
      if (!active) {
        return;
      }
      await playStoredWelcome(response.greeting, response.audio_base64, response.content_type);
    }

    async function playWelcomeAudio() {
      try {
        const response = await fetchWelcomeAudioOnce();
        if (!active) {
          return;
        }
        const encoded = response.headers.get("X-Welcome-Greeting");
        const greetingText = encoded ? decodeURIComponent(encoded) : "";
        if (!greetingText) {
          await playWavFallback();
          return;
        }
        setGreeting(greetingText);
        markWelcomeShown(greetingText);
        setWelcomePlayback("playing");
        const played = await playAudioResponse(response);
        if (!active || played.cancelled) {
          return;
        }
        if (played.audio && played.audio.size > 0) {
          const contentType = played.audio.type || "audio/mpeg";
          const audioBase64 = await blobToBase64(played.audio);
          if (!active) {
            return;
          }
          markWelcomeShown(greetingText, audioBase64, contentType);
          const url = URL.createObjectURL(played.audio);
          setWelcomeUrl(replaceUrl(welcomeUrlRef.current, url, welcomeUrlRef));
        }
        setWelcomePlayback(played.played ? "played" : "blocked");
      } catch {
        if (!active) {
          return;
        }
        await playWavFallback();
      }
    }

    void playWelcomeAudio().catch((caught: unknown) => {
      if (active) {
        setVoiceError(genieErrorMessage(caught));
      }
    });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    return () => {
      recorderRef.current?.cancel();
      speakAbortRef.current?.abort();
      stopElapsedTimer();
      if (playbackUrlRef.current) {
        URL.revokeObjectURL(playbackUrlRef.current);
      }
      if (welcomeUrlRef.current) {
        URL.revokeObjectURL(welcomeUrlRef.current);
      }
    };
  }, []);

  async function playWelcome() {
    if (!welcomeUrl) {
      return;
    }
    setWelcomePlayback("playing");
    const played = await playAudioUrl(welcomeUrl);
    if (played.cancelled) {
      return;
    }
    setWelcomePlayback(played.played ? "played" : "blocked");
  }

  async function playReply(url: string) {
    setReplyPlayback("playing");
    const played = await playAudioUrl(url);
    if (played.cancelled) {
      setReplyPlayback("idle");
      return;
    }
    setReplyPlayback(played.played ? "played" : "blocked");
    if (!played.played) {
      setVoiceError("Genie replied, but the reply audio did not finish playing. Play the reply to hear it.");
    }
  }

  async function speakLatest(turn: VoiceTurn, replyText?: string) {
    const conversationId = turn.conversationId ?? readConversationId();
    if (!conversationId) {
      throw new Error("The conversation is not ready for speech yet.");
    }
    speakAbortRef.current?.abort();
    const abort = new AbortController();
    speakAbortRef.current = abort;
    const turnId = speakTurnRef.current + 1;
    speakTurnRef.current = turnId;
    setVoicePhase("speaking");
    const language = replyText ? replySpeechLanguage(replyText, turn.language) : turn.language;
    let response: Response;
    try {
      response = await speakGenie(conversationId, language, abort.signal);
    } catch (caught) {
      if (abort.signal.aborted || speakTurnRef.current !== turnId) {
        return;
      }
      throw caught;
    }
    if (speakTurnRef.current !== turnId || abort.signal.aborted) {
      return;
    }
    setReplyPlayback("playing");
    const played = await playAudioResponse(response);
    if (speakTurnRef.current !== turnId) {
      return;
    }
    if (played.audio) {
      const url = URL.createObjectURL(played.audio);
      setPlaybackUrl(replaceUrl(playbackUrlRef.current, url, playbackUrlRef));
    }
    if (played.cancelled) {
      setReplyPlayback("idle");
      return;
    }
    setReplyPlayback(played.played ? "played" : "blocked");
    if (!played.played) {
      setVoiceError("Genie replied, but the reply audio did not finish playing. Play the reply to hear it.");
    }
  }

  async function runVoiceChat(turn: VoiceTurn) {
    setVoicePhase("chatting");
    setError(null);
    const response = await chatWithGenie(turn.transcript, readConversationId(), turn.key, turn.language);
    writeConversationId(response.conversation_id);
    setConversation(response);
    const completed: VoiceTurn = {
      ...turn,
      chatComplete: true,
      conversationId: response.conversation_id,
    };
    rememberVoiceTurn(completed);
    const reply = response.messages[response.messages.length - 1]?.content;
    await speakLatest(completed, reply);
  }

  async function processRecording() {
    const recorder = recorderRef.current;
    if (!recorder || finishingRef.current) {
      return;
    }
    finishingRef.current = true;
    stopElapsedTimer();
    setVoicePhase("transcribing");
    setVoiceError(null);
    try {
      const audio = await recorder.stop();
      recorderRef.current = null;
      const result = await transcribeGenie(audio);
      const transcript = result.transcript.trim();
      if (!transcript) {
        throw new Error("No speech was recognized. Try speaking again.");
      }
      const turn: VoiceTurn = {
        transcript,
        language: speechLanguage(result.language_code, transcript),
        key: newIdempotencyKey(),
        chatComplete: false,
        conversationId: readConversationId(),
      };
      rememberVoiceTurn(turn);
      await runVoiceChat(turn);
      setVoicePhase("idle");
    } catch (caught) {
      recorderRef.current = null;
      if (caught instanceof VoiceCaptureError) {
        setVoiceError(caught.message);
      } else {
        setVoiceError(genieErrorMessage(caught));
      }
      setVoicePhase("idle");
    } finally {
      finishingRef.current = false;
    }
  }

  async function startRecording() {
    if (phaseRef.current !== "idle" || loading || finishingRef.current) {
      return;
    }
    setVoiceError(null);
    setMicRetry(false);
    setError(null);
    setReplyPlayback("idle");
    speakAbortRef.current?.abort();
    stopPlayback();
    const recorder = createVoiceRecorder({
      onLimit: () => {
        void processRecording();
      },
    });
    recorderRef.current = recorder;
    try {
      await recorder.start();
      startedAtRef.current = Date.now();
      setElapsed(0);
      setVoicePhase("recording");
      stopElapsedTimer();
      elapsedTimerRef.current = window.setInterval(() => {
        setElapsed((Date.now() - startedAtRef.current) / 1000);
      }, 200);
    } catch (caught) {
      recorder.cancel();
      recorderRef.current = null;
      const captureError =
        caught instanceof VoiceCaptureError
          ? caught
          : new VoiceCaptureError("failed", "The microphone could not be started. Use Retry microphone, or type to Genie.");
      setVoiceError(captureError.message);
      setMicRetry(captureError.code !== "empty");
      setVoicePhase("idle");
    }
  }

  function onMicClick() {
    if (pointerTalkRef.current) {
      pointerTalkRef.current = false;
      return;
    }
    if (phaseRef.current === "recording") {
      void processRecording();
      return;
    }
    void startRecording();
  }

  function onMicPointerDown() {
    pointerTalkRef.current = true;
    if (phaseRef.current === "idle") {
      void startRecording();
    }
  }

  function onMicPointerUp() {
    if (phaseRef.current === "recording") {
      void processRecording();
    }
  }

  async function retryVoiceChat() {
    const turn = voiceTurnRef.current;
    if (!turn || turn.chatComplete || phaseRef.current !== "idle") {
      return;
    }
    setVoiceError(null);
    try {
      await runVoiceChat(turn);
      setVoicePhase("idle");
    } catch (caught) {
      setVoiceError(genieErrorMessage(caught));
      setVoicePhase("idle");
    }
  }

  async function retrySpeech() {
    const turn = voiceTurnRef.current;
    if (!turn?.chatComplete || phaseRef.current !== "idle") {
      return;
    }
    setVoiceError(null);
    try {
      await speakLatest(turn);
      setVoicePhase("idle");
    } catch (caught) {
      setVoiceError(genieErrorMessage(caught));
      setVoicePhase("idle");
    }
  }

  async function replayReply() {
    if (!playbackUrl) {
      return;
    }
    setVoiceError(null);
    await playReply(playbackUrl);
  }

  async function send(message: string, reuseKey: boolean) {
    const key = reuseKey && pendingKey && pendingMessage === message ? pendingKey : newIdempotencyKey();
    setLoading(true);
    setError(null);
    setPendingKey(key);
    setPendingMessage(message);
    try {
      const response = await chatWithGenie(message, readConversationId(), key, typedLanguage(message));
      writeConversationId(response.conversation_id);
      setConversation(response);
      setDraft("");
      setPendingKey(null);
      setPendingMessage(null);
    } catch (caught) {
      setError(genieErrorMessage(caught));
    } finally {
      setLoading(false);
    }
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    const message = draft.trim();
    if (!message || busy) {
      return;
    }
    void send(message, true);
  }

  const recording = phase === "recording";
  const processing = phase === "transcribing" || phase === "chatting" || phase === "speaking";
  const showChatRetry = Boolean(voiceTurn && !voiceTurn.chatComplete && voiceError && phase === "idle");
  const showSpeechRetry = Boolean(voiceTurn?.chatComplete && voiceError && phase === "idle");

  return (
    <section className="card genie-card">
      <p className="eyebrow">Assistant</p>
      <h1>Genie</h1>
      <p className="lede">
        Talk or type to Genie. Speech is sent to the authenticated Twiggy API. Ordering, confirmation, and cart
        rules stay on the backend.
      </p>
      {greeting ? (
        <div className="genie-welcome">
          <p className="eyebrow">Welcome</p>
          <p>{greeting}</p>
          {welcomePlayback === "playing" ? <p className="hint">Playing welcome…</p> : null}
          {welcomePlayback === "played" ? <p className="hint">Welcome played.</p> : null}
          {welcomeUrl ? (
            <button className="button button-quiet" type="button" onClick={() => void playWelcome()}>
              Play welcome
            </button>
          ) : null}
        </div>
      ) : null}
      {conversation ? (
        <>
          <SuccessState message={conversation.detail} />
          <p className="hint">
            State: {conversation.state}. {STATE_COPY[conversation.state]}
            {conversation.state === "awaiting_confirmation" || conversation.state === "awaiting_reconfirmation"
              ? " Say yes in English to place the order."
              : ""}
          </p>
        </>
      ) : (
        <p className="hint">Start by speaking or typing. Later turns reuse the conversation id returned by the API.</p>
      )}
      <div className="voice-panel">
        <button
          className={`mic-button${recording ? " is-recording" : ""}`}
          type="button"
          aria-pressed={recording}
          disabled={processing || loading}
          onClick={onMicClick}
          onPointerDown={onMicPointerDown}
          onPointerUp={onMicPointerUp}
          onPointerCancel={onMicPointerUp}
        >
          {recording ? "Stop" : "Hold"}
        </button>
        {recording ? (
          <p className="voice-status" role="status">
            Recording {formatElapsed(elapsed)} / {formatElapsed(MAX_RECORDING_SECONDS)}
          </p>
        ) : null}
        {phase === "transcribing" ? <LoadingState label="Recognizing your speech…" /> : null}
        {phase === "chatting" ? <LoadingState label="Waiting for Genie…" /> : null}
        {phase === "speaking" && replyPlayback !== "playing" ? (
          <LoadingState label="Preparing Genie's reply…" />
        ) : null}
        {voiceTurn ? (
          <p className="recognized">
            <strong>Recognized{voiceTurn.language === "te-IN" ? " (Telugu)" : " (English)"}:</strong>{" "}
            {voiceTurn.transcript}
          </p>
        ) : null}
        {replyPlayback === "playing" ? <p className="hint">Playing reply…</p> : null}
        {replyPlayback === "played" ? <p className="hint">Reply played.</p> : null}
        {replyPlayback === "blocked" ? <p className="hint">Reply audio is ready to play.</p> : null}
        {showChatRetry ? (
          <button className="button" type="button" onClick={() => void retryVoiceChat()}>
            Retry recognized message
          </button>
        ) : null}
        {showSpeechRetry ? (
          <button className="button" type="button" onClick={() => void retrySpeech()}>
            Retry speech
          </button>
        ) : null}
        {playbackUrl ? (
          <button className="button button-quiet" type="button" onClick={() => void replayReply()}>
            Play reply
          </button>
        ) : null}
      </div>
      <div className="chat-log" aria-live="polite">
        {(conversation?.messages ?? []).map((message, index) => (
          <article key={`${message.role}-${index}`} className={`bubble bubble-${message.role}`}>
            <strong>{message.role === "user" ? "You" : "Genie"}</strong>
            <p>{normalizeInrText(message.content)}</p>
          </article>
        ))}
        {voiceTurn && !voiceTurn.chatComplete ? (
          <article className="bubble bubble-user">
            <strong>You</strong>
            <p>{voiceTurn.transcript}</p>
          </article>
        ) : null}
      </div>
      {loading && phase === "idle" ? <LoadingState label="Waiting for Genie…" /> : null}
      {error ? <ErrorState message={error} /> : null}
      {voiceError ? <ErrorState message={voiceError} /> : null}
      {micRetry && phase === "idle" ? (
        <button className="button button-quiet" type="button" onClick={() => void startRecording()}>
          Retry microphone
        </button>
      ) : null}
      {error && pendingMessage ? (
        <p className="hint">Retry sends the same message with the same idempotency key.</p>
      ) : null}
      <form className="stack" onSubmit={onSubmit}>
        <label>
          Message
          <textarea
            value={draft}
            maxLength={4000}
            rows={4}
            onChange={(event) => setDraft(event.target.value)}
            placeholder="Ask for a restaurant, a dish, or help with the cart"
          />
        </label>
        <div className="actions">
          <button className="button" type="submit" disabled={busy || draft.trim() === ""}>
            {loading ? "Sending…" : "Send"}
          </button>
          {error && pendingMessage ? (
            <button
              className="button button-quiet"
              type="button"
              disabled={busy}
              onClick={() => void send(pendingMessage, true)}
            >
              Retry last message
            </button>
          ) : null}
          <button
            className="button button-quiet"
            type="button"
            disabled={recording || processing}
            onClick={() => {
              clearConversationId();
              setConversation(null);
              setError(null);
              setPendingKey(null);
              setPendingMessage(null);
              speakAbortRef.current?.abort();
              stopPlayback();
              rememberVoiceTurn(null);
            }}
          >
            New conversation
          </button>
        </div>
      </form>
    </section>
  );
}
