import { useEffect, useMemo, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { errorMessage, searchRestaurants } from "../api/client";
import type { RestaurantResponse } from "../api/types";
import { CITIES } from "../api/types";
import { useAuth } from "../auth";
import { ErrorState, LoadingState, priceBandLabel } from "../components/Feedback";

export function RestaurantsPage() {
  const { profile } = useAuth();
  const [city, setCity] = useState(profile?.city ?? "Bengaluru");
  const [cuisine, setCuisine] = useState("");
  const [veg, setVeg] = useState(false);
  const [minRating, setMinRating] = useState("");
  const [maxPrice, setMaxPrice] = useState("");
  const [maxPriceBand, setMaxPriceBand] = useState("");
  const [maxEta, setMaxEta] = useState("");
  const [restaurants, setRestaurants] = useState<RestaurantResponse[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [searched, setSearched] = useState(false);

  const cuisines = useMemo(
    () => Array.from(new Set(restaurants.map((item) => item.cuisine))).sort(),
    [restaurants],
  );

  async function runSearch(nextCity = city) {
    setLoading(true);
    setError(null);
    try {
      const results = await searchRestaurants({
        city: nextCity,
        cuisine: cuisine || undefined,
        veg: veg ? true : undefined,
        min_rating: minRating === "" ? undefined : Number(minRating),
        max_price: maxPrice === "" ? undefined : Number(maxPrice),
        max_price_band: maxPriceBand === "" ? undefined : Number(maxPriceBand),
        max_eta_minutes: maxEta === "" ? undefined : Number(maxEta),
      });
      setRestaurants(results);
      setSearched(true);
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    if (profile?.city) {
      setCity(profile.city);
      void runSearch(profile.city);
    }
    // The first search uses the signed-in profile city from the API.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [profile?.city]);

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    void runSearch();
  }

  return (
    <section>
      <div className="page-heading">
        <div>
          <p className="eyebrow">Discovery</p>
          <h1>Restaurants</h1>
          <p className="lede">
            Search uses your diet and allergens. ETA is an estimate from preparation time and distance.
          </p>
        </div>
      </div>
      <form className="card filters" onSubmit={onSubmit}>
        <label>
          City
          <select value={city} onChange={(event) => setCity(event.target.value)}>
            {CITIES.map((item) => (
              <option key={item} value={item}>
                {item}
              </option>
            ))}
          </select>
        </label>
        <label>
          Cuisine
          <input
            list="cuisine-options"
            value={cuisine}
            onChange={(event) => setCuisine(event.target.value)}
            placeholder="Any cuisine"
          />
          <datalist id="cuisine-options">
            {cuisines.map((item) => (
              <option key={item} value={item} />
            ))}
          </datalist>
        </label>
        <label>
          Minimum rating
          <input
            type="number"
            min={0}
            max={5}
            step={0.1}
            value={minRating}
            onChange={(event) => setMinRating(event.target.value)}
          />
        </label>
        <label>
          Maximum dish price
          <input type="number" min={0} value={maxPrice} onChange={(event) => setMaxPrice(event.target.value)} />
        </label>
        <label>
          Maximum price band
          <select value={maxPriceBand} onChange={(event) => setMaxPriceBand(event.target.value)}>
            <option value="">Any</option>
            <option value="1">1</option>
            <option value="2">2</option>
            <option value="3">3</option>
            <option value="4">4</option>
          </select>
        </label>
        <label>
          Maximum ETA, minutes
          <input type="number" min={0} value={maxEta} onChange={(event) => setMaxEta(event.target.value)} />
        </label>
        <label className="choice">
          <input type="checkbox" checked={veg} onChange={(event) => setVeg(event.target.checked)} />
          Vegetarian dishes only
        </label>
        <button className="button" type="submit" disabled={loading}>
          {loading ? "Searching…" : "Search"}
        </button>
      </form>
      {loading ? <LoadingState label="Loading restaurants…" /> : null}
      {error ? <ErrorState message={error} /> : null}
      {!loading && !error && searched && restaurants.length === 0 ? (
        <p className="status">No restaurants matched these filters and your profile.</p>
      ) : null}
      <div className="card-grid">
        {restaurants.map((restaurant) => (
          <article key={restaurant.id} className="card restaurant-card">
            <div className="card-topline">
              <span>{restaurant.id}</span>
              <span>{restaurant.is_open ? "Open" : "Closed"}</span>
            </div>
            <h2>
              <Link to={`/restaurants/${restaurant.id}`}>{restaurant.name}</Link>
            </h2>
            <p>
              {restaurant.cuisine} · {restaurant.city}
            </p>
            <p>
              Rating {restaurant.rating.toFixed(1)} · {priceBandLabel(restaurant.price_band)} · ETA{" "}
              {restaurant.eta_minutes} min
            </p>
            <p className="hint">{restaurant.open_hours}</p>
            <Link className="button button-quiet" to={`/restaurants/${restaurant.id}`}>
              View menu
            </Link>
          </article>
        ))}
      </div>
    </section>
  );
}
