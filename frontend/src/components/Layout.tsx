import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { useAuth } from "../auth";

export function Layout() {
  const { profile } = useAuth();
  const navigate = useNavigate();

  return (
    <div className="app-shell">
      <header className="topbar">
        <NavLink to="/genie" className="brand">
          Twiggy Genie
        </NavLink>
        <nav className="nav">
          <NavLink to="/restaurants">Restaurants</NavLink>
          <NavLink to="/cart">Cart</NavLink>
          <NavLink to="/checkout">Order preview</NavLink>
          <NavLink to="/orders">Tracking</NavLink>
          <NavLink to="/genie">Genie</NavLink>
          <NavLink to="/profile">Profile</NavLink>
        </nav>
        <div className="session">
          <span>{profile?.email ?? "Signed in"}</span>
          <button
            type="button"
            className="button button-quiet"
            onClick={() => {
              navigate("/signed-out");
            }}
          >
            Sign out
          </button>
        </div>
      </header>
      <main className="page">
        <Outlet />
      </main>
    </div>
  );
}
