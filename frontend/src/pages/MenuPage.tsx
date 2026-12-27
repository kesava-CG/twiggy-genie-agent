import { useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { addCartItem, errorMessage, getMenu, getRestaurant } from "../api/client";
import type { DishResponse, RestaurantResponse } from "../api/types";
import { useAuth } from "../auth";
import { ErrorState, LoadingState, SuccessState, formatRupees, priceBandLabel } from "../components/Feedback";

function dishHint(diet: string | undefined, allergens: string[] | undefined, dish: DishResponse): string | null {
  if (diet === "veg" && dish.veg_type !== "veg") {
    return "Does not match a vegetarian diet";
  }
  if (diet === "eggetarian" && dish.veg_type === "nonveg") {
    return "Does not match an eggetarian diet";
  }
  if (diet === "jain" && !dish.jain_friendly) {
    return "Not Jain-friendly";
  }
  const blocked = (allergens ?? []).find((allergen) => dish.allergens.includes(allergen));
  if (blocked) {
    return `Contains ${blocked}`;
  }
  return null;
}

export function MenuPage() {
  const { restaurantId = "" } = useParams();
  const { profile } = useAuth();
  const [restaurant, setRestaurant] = useState<RestaurantResponse | null>(null);
  const [menu, setMenu] = useState<DishResponse[]>([]);
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [addingId, setAddingId] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [addError, setAddError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    Promise.all([getRestaurant(restaurantId), getMenu(restaurantId)])
      .then(([nextRestaurant, nextMenu]) => {
        if (!cancelled) {
          setRestaurant(nextRestaurant);
          setMenu(nextMenu);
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
  }, [restaurantId]);

  const visible = useMemo(() => {
    const needle = query.trim().toLowerCase();
    if (!needle) {
      return menu;
    }
    return menu.filter((dish) => dish.name.toLowerCase().includes(needle) || dish.id.toLowerCase().includes(needle));
  }, [menu, query]);

  async function addDish(dish: DishResponse) {
    setAddingId(dish.id);
    setNotice(null);
    setAddError(null);
    try {
      const cart = await addCartItem(dish.id, 1);
      setNotice(`${dish.name} added. Cart total ${formatRupees(cart.total)}.`);
    } catch (caught) {
      setAddError(errorMessage(caught));
    } finally {
      setAddingId(null);
    }
  }

  if (loading) {
    return <LoadingState label="Loading menu…" />;
  }
  if (error || !restaurant) {
    return (
      <section className="card">
        <h1>Menu</h1>
        <ErrorState message={error ?? "Restaurant could not be loaded."} />
        <Link to="/restaurants">Back to restaurants</Link>
      </section>
    );
  }

  return (
    <section>
      <p>
        <Link to="/restaurants">Back to restaurants</Link>
      </p>
      <div className="page-heading">
        <div>
          <p className="eyebrow">{restaurant.id}</p>
          <h1>{restaurant.name}</h1>
          <p className="lede">
            {restaurant.cuisine} · {restaurant.city} · Rating {restaurant.rating.toFixed(1)} ·{" "}
            {priceBandLabel(restaurant.price_band)} · ETA {restaurant.eta_minutes} min ·{" "}
            {restaurant.is_open ? "Open" : "Closed"}
          </p>
          <p className="hint">{restaurant.open_hours}. Opening hours are shown by the API and are not enforced.</p>
        </div>
      </div>
      <label className="card search-field">
        Filter this menu
        <input
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="Dish name or id"
        />
      </label>
      {notice ? <SuccessState message={notice} /> : null}
      {addError ? <ErrorState message={addError} /> : null}
      {visible.length === 0 ? <p className="status">No dishes match this filter.</p> : null}
      <div className="stack">
        {visible.map((dish) => {
          const hint = dishHint(profile?.diet, profile?.allergens, dish);
          return (
            <article key={dish.id} className="card dish-row">
              <div>
                <h2>
                  {dish.name} <span className="muted">{dish.id}</span>
                </h2>
                <p>
                  {formatRupees(dish.price)} · {dish.veg_type}
                  {dish.jain_friendly ? " · Jain-friendly" : ""} · Spice {dish.spice_level} · Prep{" "}
                  {dish.prep_minutes} min · Rating {dish.rating.toFixed(1)}
                </p>
                <p className="hint">
                  Allergens: {dish.allergens.length > 0 ? dish.allergens.join(", ") : "none listed"}
                </p>
                {hint ? <p className="hint">{hint}. The cart API still makes the final decision.</p> : null}
              </div>
              <button
                className="button"
                type="button"
                disabled={addingId === dish.id || !restaurant.is_open}
                onClick={() => void addDish(dish)}
              >
                {addingId === dish.id ? "Adding…" : "Add to cart"}
              </button>
            </article>
          );
        })}
      </div>
    </section>
  );
}
