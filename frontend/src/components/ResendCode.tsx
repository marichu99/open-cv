import { useEffect, useState } from "react";
import { toast } from "sonner";
import { api } from "@/lib/api";

const COOLDOWN_SECONDS = 30;

/** "Didn't get it? Resend code" under an OTP field. Asks the server for a
 *  brand-new code (the sign-in endpoint works for any existing account,
 *  including one that was just created and isn't verified yet), then waits
 *  out a short cooldown so an impatient tap can't flood the inbox. */
export function ResendCode({ phoneNumber, onSent, disabled }: {
  phoneNumber: string;
  onSent: (debugOtp?: string) => void;
  disabled?: boolean;
}) {
  // Starts cooling down: a code was sent the moment this screen opened.
  const [wait, setWait] = useState(COOLDOWN_SECONDS);
  const [sending, setSending] = useState(false);

  useEffect(() => {
    if (wait <= 0) return;
    const t = setTimeout(() => setWait((w) => w - 1), 1000);
    return () => clearTimeout(t);
  }, [wait]);

  async function resend() {
    setSending(true);
    try {
      const res = await api.post("/api/auth/agents/otp/request", { phone_number: phoneNumber });
      toast.success("A new code is on its way — use the latest one.");
      if (res.data.debug_otp) toast.info(`Dev mode — OTP: ${res.data.debug_otp}`);
      onSent(res.data.debug_otp);
      setWait(COOLDOWN_SECONDS);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not send a new code");
    } finally {
      setSending(false);
    }
  }

  return (
    <p className="text-center text-sm text-muted-foreground">
      Didn't get the code?{" "}
      {wait > 0 ? (
        <span>Resend in {wait}s</span>
      ) : (
        <button
          type="button"
          onClick={resend}
          disabled={sending || disabled}
          className="font-medium text-primary underline-offset-2 hover:underline disabled:opacity-50"
        >
          {sending ? "Sending…" : "Resend code"}
        </button>
      )}
    </p>
  );
}
