import { useEffect, useState } from "react";
import { History, LogOut } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { positionLabel, timeAgo } from "@/lib/utils";
import type { AgentWithAssignment, AssignmentLogEntry, PositionCoverage } from "@/types";

const COVERAGE_BADGE: Record<PositionCoverage["status"], { label: string; variant: "success" | "warning" | "destructive" | "neutral" }> = {
  counted: { label: "Counted", variant: "success" },
  partial: { label: "Partly in", variant: "warning" },
  in_progress: { label: "Uploaded", variant: "neutral" },
  problem: { label: "Retake needed", variant: "destructive" },
  missing: { label: "Not yet", variant: "destructive" },
};

const CHECK_IN_LABEL: Record<string, string> = {
  practice_upload: "Practice upload",
  arrived: "Arrived",
  polls_opened: "Polls opened",
  counting_started: "Counting",
};

/** One badge per race the agent tracks — "Woman Rep: Not yet" no longer
 * hides behind "President: Counted". Streams shown when there's more than
 * one at the station. */
export function AgentCoverageBadges({ agent }: { agent: AgentWithAssignment }) {
  if (!agent.coverage || agent.coverage.length === 0) {
    return <span className="text-xs text-muted-foreground">No race assigned</span>;
  }
  return (
    <div className="flex flex-col gap-1">
      {agent.coverage.map((c) => (
        <div key={c.position_id} className="flex items-center gap-1.5 text-xs">
          <span className="w-28 truncate text-muted-foreground">{positionLabel(c.position_name)}</span>
          <Badge variant={COVERAGE_BADGE[c.status].variant}>
            {COVERAGE_BADGE[c.status].label}
            {c.streams_expected > 1 ? ` ${c.streams_counted}/${c.streams_expected}` : ""}
          </Badge>
        </div>
      ))}
    </div>
  );
}

/** Last seen + latest check-in, as one compact cell. */
export function AgentReadiness({ agent }: { agent: AgentWithAssignment }) {
  return (
    <div className="flex flex-col gap-0.5 text-xs">
      <span className="text-muted-foreground">Seen {timeAgo(agent.last_seen_at)}</span>
      {agent.last_check_in ? (
        <span>
          {CHECK_IN_LABEL[agent.last_check_in.kind] ?? agent.last_check_in.kind}{" "}
          <span className="text-muted-foreground">{timeAgo(agent.last_check_in.created_at)}</span>
        </span>
      ) : (
        <span className="text-muted-foreground">No check-in yet</span>
      )}
    </div>
  );
}

export function AssignmentHistoryDialog({ agent, onClose }: { agent: AgentWithAssignment | null; onClose: () => void }) {
  const [loaded, setLoaded] = useState<{ agentId: string; rows: AssignmentLogEntry[] } | null>(null);
  useEffect(() => {
    if (!agent) return;
    let cancelled = false;
    api
      .get<AssignmentLogEntry[]>(`/api/agents/${agent.id}/assignment-log`)
      .then((res) => !cancelled && setLoaded({ agentId: agent.id, rows: res.data }))
      .catch(() => !cancelled && setLoaded({ agentId: agent.id, rows: [] }));
    return () => {
      cancelled = true;
    };
  }, [agent]);
  const rows = agent && loaded?.agentId === agent.id ? loaded.rows : null;

  return (
    <Dialog open={!!agent} onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Assignment history — {agent?.full_name}</DialogTitle>
          <DialogDescription>Every change to this agent's station, races and campaign manager, newest first.</DialogDescription>
        </DialogHeader>
        <ol className="flex max-h-96 flex-col gap-3 overflow-y-auto text-sm">
          {rows === null && <li className="text-muted-foreground">Loading…</li>}
          {rows?.length === 0 && <li className="text-muted-foreground">No changes recorded yet.</li>}
          {rows?.map((r) => (
            <li key={r.id} className="rounded-md border border-border p-2.5">
              <div className="mb-1 text-xs text-muted-foreground">
                {new Date(r.created_at).toLocaleString()} · by {r.actor_name ?? "unknown"}
              </div>
              {r.old_station_name !== r.new_station_name && (
                <div>
                  Station: <span className="text-muted-foreground">{r.old_station_name ?? "none"}</span> →{" "}
                  <span className="font-medium">{r.new_station_name ?? "none"}</span>
                </div>
              )}
              {r.old_position_names.join() !== r.new_position_names.join() && (
                <div>
                  Races: <span className="text-muted-foreground">{r.old_position_names.map(positionLabel).join(", ") || "none"}</span> →{" "}
                  <span className="font-medium">{r.new_position_names.map(positionLabel).join(", ") || "none"}</span>
                </div>
              )}
              {r.old_campaign_manager_name !== r.new_campaign_manager_name && (
                <div>
                  Campaign manager: <span className="text-muted-foreground">{r.old_campaign_manager_name ?? "none"}</span> →{" "}
                  <span className="font-medium">{r.new_campaign_manager_name ?? "none"}</span>
                </div>
              )}
            </li>
          ))}
        </ol>
      </DialogContent>
    </Dialog>
  );
}

/** History + "sign out everywhere" buttons for one account row. */
export function AgentActionButtons({ agent, onHistory }: { agent: AgentWithAssignment; onHistory?: () => void }) {
  const [busy, setBusy] = useState(false);

  async function revoke() {
    if (!window.confirm(`Sign ${agent.full_name} out on every device now? They can sign back in with a new code.`)) return;
    setBusy(true);
    try {
      await api.post(`/api/agents/${agent.id}/revoke-sessions`);
      toast.success(`${agent.full_name} has been signed out everywhere`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not sign this account out");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      {onHistory && (
        <Button size="sm" variant="ghost" onClick={onHistory} title="Assignment history" aria-label="Assignment history">
          <History className="size-4" />
        </Button>
      )}
      <Button size="sm" variant="ghost" onClick={revoke} disabled={busy} title="Sign out everywhere" aria-label="Sign out everywhere">
        <LogOut className="size-4" />
      </Button>
    </>
  );
}
