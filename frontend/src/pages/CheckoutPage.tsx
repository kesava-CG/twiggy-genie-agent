import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { errorMessage, placeOrder, previewOrder } from "../api/client";
import type { PreviewResponse } from "../api/types";
import { useAuth } from "../auth";
import { ErrorState, LoadingState, SuccessState, formatRupees } from "../components/Feedback";
import { rememberOrderId } from "../session";

export function CheckoutPage() {
  const { profile } = useAuth();
  const navigate = useNavigate();
  const [preview, setPreview] = useState<PreviewResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [placing, setPlacing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  async function requestPreview(reconfirm: boolean) {
    setLoading(true);
    setError(null);
    setNotice(null);
    try {
      const next = await previewOrder(reconfirm);
      setPreview(next);
      if (next.requires_reconfirmation) {
        setNotice("This total needs a second confirmation before an order can be placed.");
      } else {
        setNotice("Preview ready. Confirm the order explicitly to place it.");
      }
    } catch (caught) {
      setPreview(null);
      setError(errorMessage(caught));
    } finally {
      setLoading(false);
    }
  }

  async function confirmPlace() {
    if (!preview?.confirmation_id) {
      setError("Preview the order again before placing it.");
      return;
    }
    setPlacing(true);
    setError(null);
    try {
      const order = await placeOrder(preview.confirmation_id);
      rememberOrderId(order.id);
      navigate(`/orders/${order.id}`);
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setPlacing(false);
    }
  }

  return (
    <section className="card">
      <p className="eyebrow">Checkout</p>
      <h1>Order preview</h1>
      <p className="lede">
        Preview asks the API for the current cart, total and ETA. Placement happens only after you confirm.
      </p>
      <dl className="meta">
        <div>
          <dt>Delivery address</dt>
          <dd>{profile?.address || "No address saved"}</dd>
        </div>
        <div>
          <dt>Budget</dt>
          <dd>{profile?.budget === null || profile?.budget === undefined ? "Not set" : formatRupees(profile.budget)}</dd>
        </div>
      </dl>
      <div className="actions">
        <button className="button" type="button" disabled={loading || placing} onClick={() => void requestPreview(false)}>
          {loading ? "Preparing preview…" : "Preview order"}
        </button>
        <Link className="button button-quiet" to="/cart">
          Back to cart
        </Link>
      </div>
      {loading ? <LoadingState label="Asking the API for an order preview…" /> : null}
      {error ? <ErrorState message={error} /> : null}
      {notice ? <SuccessState message={notice} /> : null}
      {preview ? (
        <div className="stack">
          <p>
            Restaurant {preview.restaurant_id} · ETA {preview.eta_minutes} min · Total {formatRupees(preview.total)}
          </p>
          <table className="table">
            <thead>
              <tr>
                <th>Dish</th>
                <th>Quantity</th>
                <th>Line total</th>
              </tr>
            </thead>
            <tbody>
              {preview.items.map((item) => (
                <tr key={item.dish_id}>
                  <td>{item.name}</td>
                  <td>{item.quantity}</td>
                  <td>{formatRupees(item.line_total)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {preview.requires_reconfirmation ? (
            <div className="notice-box">
              <p>
                Totals above ₹2,000, or above your budget, need a second preview with reconfirmation. The first
                preview does not issue a confirmation id.
              </p>
              <button
                className="button"
                type="button"
                disabled={loading || placing}
                onClick={() => void requestPreview(true)}
              >
                I confirm the higher total
              </button>
            </div>
          ) : null}
          {preview.confirmation_id ? (
            <div className="notice-box">
              <p>
                Confirmation is ready and lasts 10 minutes. It stops working if the cart, address or total changes.
              </p>
              <button className="button" type="button" disabled={placing} onClick={() => void confirmPlace()}>
                {placing ? "Placing order…" : "Place this order"}
              </button>
            </div>
          ) : null}
        </div>
      ) : (
        <p className="hint">Start by previewing the cart. Nothing is ordered until you place it.</p>
      )}
    </section>
  );
}
