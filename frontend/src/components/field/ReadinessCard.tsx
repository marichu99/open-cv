import { useCallback, useEffect, useRef, useState } from "react";
import { CheckCircle2, Circle, Loader2, XCircle } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { shrinkForUpload } from "@/lib/image";
import type { CheckIn, CheckInKind } from "@/types";

const STEPS: { kind: Exclude<CheckInKind, "practice_upload">; label: string; hint: string }[] = [
  { kind: "arrived", label: "I've arrived at my station", hint: "When you get to the polling station" },
  { kind: "polls_opened", label: "Polls have opened", hint: "When voting starts" },
  { kind: "counting_started", label: "Counting has started", hint: "When the presiding officer starts counting" },
];

/** Best-effort location: a few seconds at most, never blocks the check-in. */
function currentPosition(): Promise<GeolocationPosition | null> {
  if (!("geolocation" in navigator)) return Promise.resolve(null);
  return new Promise((resolve) => {
    navigator.geolocation.getCurrentPosition(resolve, () => resolve(null), { timeout: 8000, maximumAge: 60000 });
  });
}

/** The agent's side of readiness: a practice upload before election day
 * (proves phone, camera, connection and sign-in all work — nothing is
 * stored or counted), then one tap per election-day milestone. Each tap is
 * what tells the campaign manager this agent is where they should be. */
export function ReadinessCard({ hasStation }: { hasStation: boolean }) {
  const [checkIns, setCheckIns] = useState<CheckIn[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const load = useCallback(() => {
    api.get<CheckIn[]>("/api/field/check-ins").then((res) => setCheckIns(res.data)).catch(() => {});
  }, []);
  useEffect(() => load(), [load]);

  const done = (kind: CheckInKind) => checkIns.filter((c) => c.kind === kind).at(-1);
  const practice = done("practice_upload");

  async function checkIn(kind: CheckInKind) {
    setBusy(kind);
    try {
      const pos = await currentPosition();
      await api.post("/api/field/check-ins", {
        kind,
        latitude: pos?.coords.latitude,
        longitude: pos?.coords.longitude,
        accuracy_m: pos?.coords.accuracy,
      });
      toast.success("Checked in — your campaign manager can see it");
      load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not check in");
    } finally {
      setBusy(null);
    }
  }

  async function practiceUpload(file: File) {
    setBusy("practice_upload");
    try {
      const body = new FormData();
      body.append("image", await shrinkForUpload(file));
      const res = await api.post<CheckIn>("/api/field/practice-upload", body);
      if (res.data.passed) toast.success("Practice upload worked — you're ready for election day");
      else toast.error(res.data.note ?? "That photo wouldn't be readable — try again");
      load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Practice upload failed — check your connection");
    } finally {
      setBusy(null);
      if (fileRef.current) fileRef.current.value = "";
    }
  }

  return (
    <Card className="h-fit">
      <CardHeader>
        <CardTitle>Readiness</CardTitle>
        <CardDescription>Let your campaign manager know you're in place. Location is shared if your phone allows it.</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <div className="flex flex-col gap-1.5 rounded-md border border-border p-3">
          <div className="flex items-center gap-2 text-sm font-medium">
            {practice?.passed ? (
              <CheckCircle2 className="size-4 text-primary" />
            ) : practice ? (
              <XCircle className="size-4 text-destructive" />
            ) : (
              <Circle className="size-4 text-muted-foreground" />
            )}
            Practice upload
          </div>
          <p className="text-xs text-muted-foreground">
            {practice?.passed
              ? "Done — your phone and connection work."
              : practice?.note ?? "Before election day: photograph any printed page. Nothing is saved or counted."}
          </p>
          <input
            ref={fileRef}
            type="file"
            accept="image/*"
            capture="environment"
            className="hidden"
            onChange={(e) => e.target.files?.[0] && practiceUpload(e.target.files[0])}
          />
          <Button size="sm" variant="outline" disabled={busy !== null} onClick={() => fileRef.current?.click()}>
            {busy === "practice_upload" ? <Loader2 className="size-4 animate-spin" /> : practice ? "Try again" : "Take a practice photo"}
          </Button>
        </div>

        {STEPS.map((step) => {
          const at = done(step.kind);
          return (
            <Button
              key={step.kind}
              variant={at ? "ghost" : "outline"}
              className="h-auto justify-start gap-2 py-2 text-left"
              disabled={busy !== null || !hasStation}
              onClick={() => checkIn(step.kind)}
              title={hasStation ? step.hint : "You need an assigned station first"}
            >
              {busy === step.kind ? (
                <Loader2 className="size-4 shrink-0 animate-spin" />
              ) : at ? (
                <CheckCircle2 className="size-4 shrink-0 text-primary" />
              ) : (
                <Circle className="size-4 shrink-0 text-muted-foreground" />
              )}
              <span className="flex flex-col">
                <span className="text-sm">{step.label}</span>
                <span className="text-xs font-normal text-muted-foreground">
                  {at ? `Checked in at ${new Date(at.created_at).toLocaleTimeString()}` : step.hint}
                </span>
              </span>
            </Button>
          );
        })}
      </CardContent>
    </Card>
  );
}
