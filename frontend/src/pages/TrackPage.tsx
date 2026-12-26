import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { cancelOrder, errorMessage, trackOrder } from "../api/client";
import type { OrderResponse } from "../api/types";
import { ErrorState, LoadingState, SuccessState, formatRupees } from "../components/Feedback";
import { rememberOrderId } from "../session";

const CANCELABLE = new Set(["PLACED", "ACCEPTED", "PREPARING"]);

export function TrackPage() {
  const { orderId = "" } = useParams();
  const [order, setOrder] = useState<OrderResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [cancelling, setCancelling] = useState(false);

  async function refresh(showLoading: boolean) {
    if (showLoading) {
      setLoading(true);
    }
    setError(null);
    try {
      const next = await trackOrder(orderId);
      rememberOrderId(next.id);
      setOrder(next);
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void refresh(true);
    const timer = window.setInterval(() => {
      void refresh(false);
    }, 20000);
    return () => window.clearInterval(timer);
    // Refresh when the route order id changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [orderId]);

  async function onCancel() {
    setCancelling(true);
    setError(null);
    setNotice(null);
    try {
      const next = await cancelOrder(orderId);
      setOrder(next);
      setNotice("Order cancelled.");
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setCancelling(false);
    }
  }

  if (loading) {
    return <LoadingState label="Loading order…" />;
  }

  return (
    <section className="card">
      <p>
        <Link to="/orders">Back to tracking</Link>
      </p>
      <p className="eyebrow">Tracking</p>
      <h1>Order status</h1>
      <p className="lede">
        Status is a time-based simulation. It is recalculated when the order is read. This page refreshes every 20
        seconds.
      </p>
      {error ? <ErrorState message={error} /> : null}
      {notice ? <SuccessState message={notice} /> : null}
      {order ? (
        <>
          <dl className="meta">
            <div>
              <dt>Order id</dt>
              <dd>{order.id}</dd>
            </div>
            <div>
              <dt>Status</dt>
              <dd>{order.status}</dd>
            </div>
            <div>
              <dt>Restaurant</dt>
              <dd>{order.restaurant_id}</dd>
            </div>
            <div>
              <dt>Total</dt>
              <dd>{formatRupees(order.total)}</dd>
            </div>
            <div>
              <dt>ETA</dt>
              <dd>{order.eta_minutes} min</dd>
            </div>
            <div>
              <dt>Address</dt>
              <dd>{order.address || "Not set"}</dd>
            </div>
          </dl>
          <table className="table">
            <thead>
              <tr>
                <th>Dish</th>
                <th>Quantity</th>
                <th>Unit price</th>
              </tr>
            </thead>
            <tbody>
              {order.items.map((item) => (
                <tr key={item.dish_id}>
                  <td>{item.dish_name}</td>
                  <td>{item.quantity}</td>
                  <td>{formatRupees(item.unit_price)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="actions">
            <button className="button button-quiet" type="button" onClick={() => void refresh(true)}>
              Refresh status
            </button>
            {CANCELABLE.has(order.status) ? (
              <button className="button" type="button" disabled={cancelling} onClick={() => void onCancel()}>
                {cancelling ? "Cancelling…" : "Cancel order"}
              </button>
            ) : null}
          </div>
        </>
      ) : null}
    </section>
  );
}
