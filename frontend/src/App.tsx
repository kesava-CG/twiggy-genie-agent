import { Navigate, Route, Routes } from "react-router-dom";
import { useAuth } from "./auth";
import { Layout } from "./components/Layout";
import { ErrorState, LoadingState } from "./components/Feedback";
import { CartPage } from "./pages/CartPage";
import { CheckoutPage } from "./pages/CheckoutPage";
import { GeniePage } from "./pages/GeniePage";
import { LoginPage } from "./pages/LoginPage";
import { MenuPage } from "./pages/MenuPage";
import { OrdersPage } from "./pages/OrdersPage";
import { ProfilePage } from "./pages/ProfilePage";
import { RegisterPage } from "./pages/RegisterPage";
import { RestaurantsPage } from "./pages/RestaurantsPage";
import { TrackPage } from "./pages/TrackPage";
import { readToken } from "./session";

function RequireAuth() {
  const { profile, loading, error, refreshProfile } = useAuth();
  if (loading) {
    return (
      <div className="auth-page">
        <LoadingState label="Checking your session…" />
      </div>
    );
  }
  if (!readToken()) {
    return <Navigate to="/login" replace />;
  }
  if (!profile) {
    return (
      <div className="auth-page">
        <section className="card">
          <h1>Session</h1>
          <ErrorState message={error ?? "Could not load your profile."} />
          <button className="button" type="button" onClick={() => void refreshProfile()}>
            Retry
          </button>
        </section>
      </div>
    );
  }
  return <Layout />;
}

export function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/register" element={<RegisterPage />} />
      <Route element={<RequireAuth />}>
        <Route path="/" element={<RestaurantsPage />} />
        <Route path="/restaurants/:restaurantId" element={<MenuPage />} />
        <Route path="/cart" element={<CartPage />} />
        <Route path="/checkout" element={<CheckoutPage />} />
        <Route path="/orders" element={<OrdersPage />} />
        <Route path="/orders/:orderId" element={<TrackPage />} />
        <Route path="/genie" element={<GeniePage />} />
        <Route path="/profile" element={<ProfilePage />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
