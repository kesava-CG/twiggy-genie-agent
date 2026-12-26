export function LoadingState({ label }: { label: string }) {
  return (
    <p className="status status-loading" role="status">
      {label}
    </p>
  );
}

export function ErrorState({ message }: { message: string }) {
  return (
    <p className="status status-error" role="alert">
      {message}
    </p>
  );
}

export function SuccessState({ message }: { message: string }) {
  return (
    <p className="status status-success" role="status">
      {message}
    </p>
  );
}

export function formatRupees(amount: number): string {
  return `₹${amount}`;
}

const DOLLAR_AMOUNT = /\$\s*(\d+(?:,\d{3})*(?:\.\d+)?)/g;

export function normalizeInrText(text: string): string {
  return text.replace(DOLLAR_AMOUNT, "₹$1");
}

export function priceBandLabel(band: number): string {
  return "₹".repeat(Math.min(Math.max(band, 1), 4));
}
