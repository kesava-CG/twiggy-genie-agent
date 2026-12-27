import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { errorMessage, getCart, removeCartItem, updateCartItem } from "../api/client";
import type { CartResponse } from "../api/types";
import { ErrorState, LoadingState, SuccessState, formatRupees } from "../components/Feedback";

export function CartPage() {
  const [cart, setCart] = useState<CartResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busyDish, setBusyDish] = useState<string | null>(null);

  async function loadCart() {
    setLoading(true);
    setError(null);
    try {
      setCart(await getCart());
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void loadCart();
  }, []);

  async function changeQuantity(dishId: string, quantity: number) {
    setBusyDish(dishId);
    setError(null);
    setNotice(null);
    try {
      const next = await updateCartItem(dishId, quantity);
      setCart(next);
      setNotice("Cart updated.");
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setBusyDish(null);
    }
  }

  async function removeDish(dishId: string) {
    setBusyDish(dishId);
    setError(null);
    setNotice(null);
    try {
      const next = await removeCartItem(dishId);
      setCart(next);
      setNotice("Item removed.");
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setBusyDish(null);
    }
  }

  if (loading) {
    return <LoadingState label="Loading cart…" />;
  }

  return (
    <section className="card">
      <p className="eyebrow">Cart</p>
      <h1>Your cart</h1>
      {error ? <ErrorState message={error} /> : null}
      {notice ? <SuccessState message={notice} /> : null}
      {!cart || cart.items.length === 0 ? (
        <p>
          The cart is empty. <Link to="/restaurants">Browse restaurants</Link>
        </p>
      ) : (
        <>
          <p className="hint">Restaurant {cart.restaurant_id}. Cart changes invalidate an unused order preview.</p>
          <table className="table">
            <thead>
              <tr>
                <th>Dish</th>
                <th>Price</th>
                <th>Quantity</th>
                <th>Line total</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {cart.items.map((item) => (
                <tr key={item.dish_id}>
                  <td>
                    {item.name}
                    <div className="muted">{item.dish_id}</div>
                  </td>
                  <td>{formatRupees(item.unit_price)}</td>
                  <td>
                    <input
                      className="qty"
                      type="number"
                      min={1}
                      max={20}
                      value={item.quantity}
                      disabled={busyDish === item.dish_id}
                      onChange={(event) => {
                        const quantity = Number(event.target.value);
                        if (quantity >= 1 && quantity <= 20) {
                          void changeQuantity(item.dish_id, quantity);
                        }
                      }}
                    />
                  </td>
                  <td>{formatRupees(item.line_total)}</td>
                  <td>
                    <button
                      className="button button-quiet"
                      type="button"
                      disabled={busyDish === item.dish_id}
                      onClick={() => void removeDish(item.dish_id)}
                    >
                      Remove
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="total">Total {formatRupees(cart.total)}</p>
          <Link className="button" to="/checkout">
            Review order
          </Link>
        </>
      )}
    </section>
  );
}
