import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { errorMessage, listOrders } from "../api/client";
import type { OrderResponse } from "../api/types";
import { ErrorState, LoadingState, formatRupees } from "../components/Feedback";

export function OrdersPage() {
  const navigate = useNavigate();
  const [orderId, setOrderId] = useState("");
  const [orders, setOrders] = useState<OrderResponse[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    listOrders()
      .then((results) => {
        if (!cancelled) {
          setOrders(results);
        }
      })
      .catch((caught: unknown) => {
        if (!cancelled) {
          setError(errorMessage(caught));
        }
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

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    const trimmed = orderId.trim();
    if (trimmed) {
      navigate(`/orders/${trimmed}`);
    }
  }

  return (
    <section className="card">
      <p className="eyebrow">Orders</p>
      <h1>Order tracking</h1>
      <p className="lede">
        This list comes from the signed-in account. You can also open one order by id.
      </p>
      <form className="inline-form" onSubmit={onSubmit}>
        <label>
          Order id
          <input value={orderId} onChange={(event) => setOrderId(event.target.value)} required />
        </label>
        <button className="button" type="submit">
          Track order
        </button>
      </form>
      {loading ? <LoadingState label="Loading orders…" /> : null}
      {error ? <ErrorState message={error} /> : null}
      {orders.length === 0 && !loading && !error ? <p className="hint">No orders yet.</p> : null}
      <div className="stack">
        {orders.map((order) => (
          <article key={order.id} className="card dish-row">
            <div>
              <h2>
                <Link to={`/orders/${order.id}`}>{order.id}</Link>
              </h2>
              <p>
                {order.status} · {formatRupees(order.total)} · ETA {order.eta_minutes} min
              </p>
            </div>
            <Link className="button button-quiet" to={`/orders/${order.id}`}>
              Open
            </Link>
          </article>
        ))}
      </div>
    </section>
  );
}
