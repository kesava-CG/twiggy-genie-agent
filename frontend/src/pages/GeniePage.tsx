import { useEffect, useState, type FormEvent } from "react";
import {
  ApiError,
  chatWithGenie,
  genieErrorMessage,
  getGenieConversation,
  newIdempotencyKey,
} from "../api/client";
import type { GenieChatResponse } from "../api/types";
import { ErrorState, LoadingState, SuccessState, normalizeInrText } from "../components/Feedback";
import { clearConversationId, readConversationId, writeConversationId } from "../session";

const STATE_COPY: Record<GenieChatResponse["state"], string> = {
  collecting: "Genie is collecting what you want.",
  awaiting_clarification: "Genie needs a clarification before continuing.",
  awaiting_confirmation: "Reply yes only if you want Genie to place the previewed order.",
  awaiting_reconfirmation: "This total needs another explicit yes before Genie can place it.",
  ordered: "Genie placed an order in this conversation.",
};

export function GeniePage() {
  const [draft, setDraft] = useState("");
  const [conversation, setConversation] = useState<GenieChatResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pendingKey, setPendingKey] = useState<string | null>(null);
  const [pendingMessage, setPendingMessage] = useState<string | null>(null);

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

  async function send(message: string, reuseKey: boolean) {
    const key = reuseKey && pendingKey && pendingMessage === message ? pendingKey : newIdempotencyKey();
    setLoading(true);
    setError(null);
    setPendingKey(key);
    setPendingMessage(message);
    try {
      const response = await chatWithGenie(message, readConversationId(), key);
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
    if (!message || loading) {
      return;
    }
    void send(message, true);
  }

  return (
    <section className="card genie-card">
      <p className="eyebrow">Assistant</p>
      <h1>Genie</h1>
      <p className="lede">
        Chat goes to the authenticated Genie route. The browser does not call Gemini or the MCP server. Tool use,
        diet rules and order placement stay on the backend.
      </p>
      {conversation ? (
        <>
          <SuccessState message={conversation.detail} />
          <p className="hint">
            State: {conversation.state}. {STATE_COPY[conversation.state]}
          </p>
        </>
      ) : (
        <p className="hint">Start a conversation. Later turns reuse the conversation id returned by the API.</p>
      )}
      <div className="chat-log" aria-live="polite">
        {(conversation?.messages ?? []).map((message, index) => (
          <article key={`${message.role}-${index}`} className={`bubble bubble-${message.role}`}>
            <strong>{message.role === "user" ? "You" : "Genie"}</strong>
            <p>{normalizeInrText(message.content)}</p>
          </article>
        ))}
      </div>
      {loading ? <LoadingState label="Waiting for Genie…" /> : null}
      {error ? <ErrorState message={error} /> : null}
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
          <button className="button" type="submit" disabled={loading || draft.trim() === ""}>
            {loading ? "Sending…" : "Send"}
          </button>
          {error && pendingMessage ? (
            <button className="button button-quiet" type="button" disabled={loading} onClick={() => void send(pendingMessage, true)}>
              Retry last message
            </button>
          ) : null}
          <button
            className="button button-quiet"
            type="button"
            onClick={() => {
              clearConversationId();
              setConversation(null);
              setError(null);
              setPendingKey(null);
              setPendingMessage(null);
            }}
          >
            New conversation
          </button>
        </div>
      </form>
    </section>
  );
}
