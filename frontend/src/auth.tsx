import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { ApiError, errorMessage, getProfile, login, register } from "./api/client";
import type { LoginRequest, ProfileResponse, RegisterRequest } from "./api/types";
import { clearToken, readToken, writeToken } from "./session";
import { forgetWelcome } from "./voice/welcome";

interface AuthContextValue {
  profile: ProfileResponse | null;
  loading: boolean;
  error: string | null;
  signIn: (body: LoginRequest) => Promise<void>;
  signUp: (body: RegisterRequest) => Promise<void>;
  signOut: () => void;
  refreshProfile: () => Promise<void>;
  setProfile: (profile: ProfileResponse) => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [profile, setProfile] = useState<ProfileResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const refreshProfile = useCallback(async () => {
    if (!readToken()) {
      setProfile(null);
      setError(null);
      setLoading(false);
      return;
    }
    setLoading(true);
    try {
      const next = await getProfile();
      setProfile(next);
      setError(null);
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 401) {
        forgetWelcome();
        clearToken();
        setProfile(null);
      }
      setError(errorMessage(caught));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshProfile();
  }, [refreshProfile]);

  const signIn = useCallback(async (body: LoginRequest) => {
    const token = await login(body);
    forgetWelcome();
    writeToken(token.token);
    await refreshProfile();
  }, [refreshProfile]);

  const signUp = useCallback(async (body: RegisterRequest) => {
    const token = await register(body);
    forgetWelcome();
    writeToken(token.token);
    await refreshProfile();
  }, [refreshProfile]);

  const signOut = useCallback(() => {
    forgetWelcome();
    clearToken();
    setProfile(null);
    setError(null);
  }, []);

  const value = useMemo(
    () => ({
      profile,
      loading,
      error,
      signIn,
      signUp,
      signOut,
      refreshProfile,
      setProfile,
    }),
    [profile, loading, error, signIn, signUp, signOut, refreshProfile],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const value = useContext(AuthContext);
  if (!value) {
    throw new Error("useAuth must be used inside AuthProvider");
  }
  return value;
}
