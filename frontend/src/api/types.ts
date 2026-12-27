export type Diet = "veg" | "jain" | "eggetarian" | "nonveg";

export const DIETS: Diet[] = ["veg", "jain", "eggetarian", "nonveg"];

export const CITIES = ["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"] as const;

export const ALLERGENS = ["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"] as const;

export interface TokenResponse {
  token: string;
}

export interface RegisterRequest {
  email: string;
  password: string;
  display_name?: string | null;
  diet: Diet;
  allergens: string[];
  city: string;
  budget?: number | null;
  address?: string | null;
  lat?: number | null;
  lng?: number | null;
}

export interface LoginRequest {
  email: string;
  password: string;
}

export interface ProfileResponse {
  user_id: string;
  email: string | null;
  display_name: string | null;
  diet: Diet;
  allergens: string[];
  city: string;
  budget: number | null;
  address: string | null;
  lat: number | null;
  lng: number | null;
}

export interface ProfileUpdate {
  display_name?: string | null;
  diet?: Diet | null;
  allergens?: string[] | null;
  city?: string | null;
  budget?: number | null;
  address?: string | null;
  lat?: number | null;
  lng?: number | null;
}

export interface RestaurantResponse {
  id: string;
  name: string;
  city: string;
  cuisine: string;
  lat: number;
  lng: number;
  rating: number;
  open_hours: string;
  is_open: boolean;
  price_band: number;
  eta_minutes: number;
}

export interface DishResponse {
  id: string;
  restaurant_id: string;
  name: string;
  veg_type: string;
  jain_friendly: boolean;
  spice_level: number;
  allergens: string[];
  price: number;
  prep_minutes: number;
  rating: number;
}

export interface CartLine {
  dish_id: string;
  name: string;
  quantity: number;
  unit_price: number;
  line_total: number;
}

export interface CartResponse {
  restaurant_id: string | null;
  items: CartLine[];
  total: number;
}

export interface PreviewResponse {
  confirmation_id: string | null;
  kind: string | null;
  total: number;
  requires_reconfirmation: boolean;
  restaurant_id: string;
  eta_minutes: number;
  items: CartLine[];
}

export interface OrderItemResponse {
  dish_id: string;
  dish_name: string;
  unit_price: number;
  quantity: number;
}

export interface OrderResponse {
  id: string;
  restaurant_id: string;
  status: string;
  total: number;
  address: string | null;
  eta_minutes: number;
  items: OrderItemResponse[];
}

export type ConversationState =
  | "collecting"
  | "awaiting_clarification"
  | "awaiting_confirmation"
  | "awaiting_reconfirmation"
  | "ordered";

export interface GenieMessageResponse {
  role: "user" | "assistant";
  content: string;
}

export interface GenieChatResponse {
  conversation_id: string;
  status: "ok" | "not_ready";
  detail: string;
  state: ConversationState;
  messages: GenieMessageResponse[];
}

export interface HealthResponse {
  status: string;
}

export interface VoiceWelcomeResponse {
  greeting: string;
  language_code: "en-IN";
  speaker: string;
  content_type: "audio/wav" | "audio/mpeg";
  audio_base64: string;
}

export interface VoiceTranscribeResponse {
  transcript: string;
  language_code: string | null;
  language_probability: number | null;
}

export type VoiceSpeakLanguage = "en-IN" | "te-IN";

export interface RestaurantSearch {
  city?: string;
  cuisine?: string;
  veg?: boolean;
  min_rating?: number;
  max_price?: number;
  max_price_band?: number;
  max_eta_minutes?: number;
}
