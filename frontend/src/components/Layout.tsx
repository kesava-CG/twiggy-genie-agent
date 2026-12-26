import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { useAuth } from "../auth";

export function Layout() {
  const { profile, signOut } = useAuth();
  const navigate = useNavigate();

  return (
    <div className="app-shell">
      <header className="topbar">
        <NavLink to="/" className="brand">
          Twiggy Genie
        </NavLink>
        <nav className="nav">
          <NavLink to="/">Restaurants</NavLink>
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
              signOut();
              navigate("/login");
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
