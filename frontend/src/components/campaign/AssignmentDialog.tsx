import { useEffect, useState } from "react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { useCounties, useConstituencies, useWards, useStations } from "@/lib/hooks";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from "@/components/ui/dialog";
import { positionLabel, cn } from "@/lib/utils";
import type { AgentWithAssignment, ElectivePosition } from "@/types";

/** Sets a field agent's station and race(s). Campaign managers use it for
 * their own agents; an aspirant can use it for any agent in their campaign
 * and, given `campaignManagers`, also hand the agent to a different
 * campaign manager (e.g. when one drops out on election morning). */
export function AssignmentDialog({
  agent,
  onClose,
  onSaved,
  campaignManagers,
}: {
  agent: AgentWithAssignment | null;
  onClose: () => void;
  onSaved: () => void;
  campaignManagers?: { id: string; full_name: string }[];
}) {
  const [campaignManagerId, setCampaignManagerId] = useState<string | null>(null);
  const [countyId, setCountyId] = useState<string | null>(null);
  const [constituencyId, setConstituencyId] = useState<string | null>(null);
  const [wardId, setWardId] = useState<string | null>(null);
  const [stationId, setStationId] = useState<string | null>(null);
  const [positionIds, setPositionIds] = useState<string[]>([]);
  const [positions, setPositions] = useState<ElectivePosition[]>([]);
  const [busy, setBusy] = useState(false);

  function togglePosition(id: string) {
    setPositionIds((prev) => (prev.includes(id) ? prev.filter((p) => p !== id) : [...prev, id]));
  }

  const counties = useCounties();
  const constituencies = useConstituencies(countyId);
  const wards = useWards(constituencyId);
  const stations = useStations(wardId);

  useEffect(() => {
    api.get<ElectivePosition[]>("/api/positions").then((res) => setPositions(res.data));
  }, []);

  useEffect(() => {
    if (!agent) return;
    setCampaignManagerId(agent.assigned_by ?? null);
    setStationId(agent.assigned_station_id ?? null);
    if (agent.assigned_station_id) {
      // A station is already set — resolve its own chain, same as before.
      // (Also covers position_ids: leave the campaign manager's earlier
      // choice exactly as it was rather than re-deriving it.)
      setPositionIds(agent.position_ids);
      api.get(`/api/geography/stations/${agent.assigned_station_id}/ancestors`).then((res) => {
        const { ward, constituency, county } = res.data;
        if (county) setCountyId(county.id);
        if (constituency) setConstituencyId(constituency.id);
        if (ward) setWardId(ward.id);
      });
      return;
    }

    // No station yet — start from what this agent's campaign-manager ->
    // aspirant chain already implies (see backend services/candidates.py's
    // inherited_assignment) instead of a blank slate across all 47
    // counties. The campaign manager still has to pick ward + station
    // themselves; this just saves re-deriving the obvious county/race, and
    // the backend rejects a station outside it regardless of what's shown
    // here (see assign_station's cross-check).
    const inherited = agent.inherited_assignment;
    setPositionIds(agent.position_ids.length > 0 || !inherited?.position ? agent.position_ids : [inherited.position.id]);
    setCountyId(inherited?.county?.id ?? null);
    setConstituencyId(inherited?.constituency?.id ?? null);
    setWardId(inherited?.ward?.id ?? null);
  }, [agent]);

  async function save() {
    if (!agent) return;
    setBusy(true);
    try {
      await api.patch(`/api/agents/${agent.id}/assignment`, {
        assigned_station_id: stationId,
        position_ids: positionIds,
        ...(campaignManagers && campaignManagerId && campaignManagerId !== agent.assigned_by
          ? { campaign_manager_id: campaignManagerId }
          : {}),
      });
      toast.success("Assignment updated");
      onSaved();
      onClose();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not update assignment");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={!!agent} onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Assign {agent?.full_name}</DialogTitle>
          <DialogDescription>
            Set the ward/polling station this agent reports from and the elective position(s) they're tracking — one
            agent at a station commonly covers more than one race at once.
          </DialogDescription>
        </DialogHeader>

        {agent?.inherited_assignment && !agent.assigned_station_id && (
          <p className="rounded-md bg-muted/60 p-2.5 text-xs text-muted-foreground">
            Pre-filled from <span className="font-medium text-foreground">{agent.inherited_assignment.aspirant_name}</span>'s{" "}
            {agent.inherited_assignment.position ? positionLabel(agent.inherited_assignment.position.name) : "race"}
            {agent.inherited_assignment.county || agent.inherited_assignment.constituency || agent.inherited_assignment.ward
              ? " in " +
                [
                  agent.inherited_assignment.ward?.name,
                  agent.inherited_assignment.constituency?.name,
                  agent.inherited_assignment.county?.name,
                ]
                  .filter(Boolean)[0]
              : ""}
            . Just narrow it down to the ward and polling station below.
          </p>
        )}

        <div className="flex flex-col gap-4">
          {campaignManagers && (
            <div className="flex flex-col gap-1.5">
              <label className="text-xs font-medium uppercase text-muted-foreground">Campaign manager</label>
              <Select value={campaignManagerId ?? ""} onValueChange={setCampaignManagerId}>
                <SelectTrigger>
                  <SelectValue placeholder="Select campaign manager" />
                </SelectTrigger>
                <SelectContent>
                  {campaignManagers.map((cm) => (
                    <SelectItem key={cm.id} value={cm.id}>
                      {cm.full_name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          )}

          <div className="flex flex-col gap-1.5">
            <label className="text-xs font-medium uppercase text-muted-foreground">Elective positions</label>
            <div className="flex flex-col gap-1.5 rounded-md border border-border p-3">
              {positions.map((p) => (
                <label key={p.id} className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    className={cn("size-4 rounded border-border accent-primary")}
                    checked={positionIds.includes(p.id)}
                    onChange={() => togglePosition(p.id)}
                  />
                  {positionLabel(p.name)}
                </label>
              ))}
            </div>
          </div>

          <div className="flex flex-col gap-1.5">
            <label className="text-xs font-medium uppercase text-muted-foreground">County</label>
            <Select
              value={countyId ?? ""}
              onValueChange={(v) => {
                setCountyId(v);
                setConstituencyId(null);
                setWardId(null);
                setStationId(null);
              }}
            >
              <SelectTrigger>
                <SelectValue placeholder="Select county" />
              </SelectTrigger>
              <SelectContent>
                {counties.map((c) => (
                  <SelectItem key={c.id} value={c.id}>
                    {c.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          <div className="flex flex-col gap-1.5">
            <label className="text-xs font-medium uppercase text-muted-foreground">Constituency</label>
            <Select
              value={constituencyId ?? ""}
              onValueChange={(v) => {
                setConstituencyId(v);
                setWardId(null);
                setStationId(null);
              }}
              disabled={!countyId}
            >
              <SelectTrigger>
                <SelectValue placeholder="Select constituency" />
              </SelectTrigger>
              <SelectContent>
                {constituencies.map((c) => (
                  <SelectItem key={c.id} value={c.id}>
                    {c.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          <div className="flex flex-col gap-1.5">
            <label className="text-xs font-medium uppercase text-muted-foreground">Ward</label>
            <Select
              value={wardId ?? ""}
              onValueChange={(v) => {
                setWardId(v);
                setStationId(null);
              }}
              disabled={!constituencyId}
            >
              <SelectTrigger>
                <SelectValue placeholder="Select ward" />
              </SelectTrigger>
              <SelectContent>
                {wards.map((w) => (
                  <SelectItem key={w.id} value={w.id}>
                    {w.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          <div className="flex flex-col gap-1.5">
            <label className="text-xs font-medium uppercase text-muted-foreground">Polling station</label>
            <Select value={stationId ?? ""} onValueChange={setStationId} disabled={!wardId}>
              <SelectTrigger>
                <SelectValue placeholder="Select station" />
              </SelectTrigger>
              <SelectContent>
                {stations.map((s) => (
                  <SelectItem key={s.id} value={s.id}>
                    {s.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          <Button onClick={save} disabled={busy}>
            {busy ? "Saving…" : "Save assignment"}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
