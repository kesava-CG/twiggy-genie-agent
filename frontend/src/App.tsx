import { useEffect } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import { useAuth } from "./auth";
import { Layout } from "./components/Layout";
import { ErrorState, LoadingState } from "./components/Feedback";
import { CartPage } from "./pages/CartPage";
import { CheckoutPage } from "./pages/CheckoutPage";
import { GeniePage } from "./pages/GeniePage";
import { LoginPage } from "./pages/LoginPage";
import { MenuPage } from "./pages/MenuPage";
import { OnboardingPage } from "./pages/OnboardingPage";
import { OrdersPage } from "./pages/OrdersPage";
import { ProfilePage } from "./pages/ProfilePage";
import { RegisterPage } from "./pages/RegisterPage";
import { RestaurantsPage } from "./pages/RestaurantsPage";
import { TrackPage } from "./pages/TrackPage";
import { readToken } from "./session";

function SessionLoading() {
  return (
    <div className="auth-page">
      <LoadingState label="Checking your session…" />
    </div>
  );
}

function SignedOutRoute() {
  const { profile, signOut } = useAuth();
  useEffect(() => {
    signOut();
  }, [signOut]);
  if (profile) {
    return <SessionLoading />;
  }
  return <Navigate to="/" replace />;
}

function HomeRoute() {
  const { loading } = useAuth();
  if (loading) {
    return <SessionLoading />;
  }
  if (readToken()) {
    return <Navigate to="/genie" replace />;
  }
  return <OnboardingPage />;
}

function RequireAuth() {
  const { profile, loading, error, refreshProfile } = useAuth();
  const location = useLocation();
  if (loading) {
    return <SessionLoading />;
  }
  if (!readToken()) {
    return <Navigate to="/login" replace state={{ from: `${location.pathname}${location.search}` }} />;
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
      <Route path="/" element={<HomeRoute />} />
      <Route path="/onboarding" element={<Navigate to="/" replace />} />
      <Route path="/login" element={<LoginPage />} />
      <Route path="/register" element={<RegisterPage />} />
      <Route path="/signed-out" element={<SignedOutRoute />} />
      <Route element={<RequireAuth />}>
        <Route path="/restaurants" element={<RestaurantsPage />} />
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
