import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useAuth } from "@/lib/auth-context";
import { useAgentsWithCoverage, useSubmissionsFeed, usePositionsWithData, useCampaignManagerScores } from "@/lib/hooks";
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Button } from "@/components/ui/button";
import { SubmissionsTable } from "@/components/dashboard/SubmissionsTable";
import { SubmissionAuditPanel } from "@/components/dashboard/SubmissionAuditPanel";
import { PendingApprovals } from "@/components/admin/PendingApprovals";
import { CoverageMapCard } from "@/components/maps/CoverageMapCard";
import { CampaignManagerScorecard } from "@/components/campaign/CampaignManagerScorecard";
import { AssignmentDialog } from "@/components/campaign/AssignmentDialog";
import {
  AgentActionButtons,
  AgentCoverageBadges,
  AgentReadiness,
  AssignmentHistoryDialog,
} from "@/components/campaign/AgentTools";
import { positionLabel } from "@/lib/utils";
import type { AgentWithAssignment } from "@/types";

export function AspirantPage() {
  const { agent } = useAuth();
  const { agents, refresh } = useAgentsWithCoverage();
  const { data: submissions } = useSubmissionsFeed({});
  const { data: positions } = usePositionsWithData();
  const { data: campaignManagers } = useCampaignManagerScores();
  const [activeId, setActiveId] = useState<string | null>(null);
  const [reassigning, setReassigning] = useState<AgentWithAssignment | null>(null);
  const [historyFor, setHistoryFor] = useState<AgentWithAssignment | null>(null);

  const isAspirant = agent?.role === "aspirant";
  const candidate = agent?.candidate ?? null;
  const candidatePosition = positions.find((p) => p.id === candidate?.position_id);
  const assigned = agents.filter((a) => a.assigned_station_id);
  const fullyCounted = assigned.filter((a) => a.has_tallied_submission).length;
  const formsExpected = assigned.reduce((s, a) => s + (a.forms_expected ?? 0), 0);
  const formsCounted = assigned.reduce((s, a) => s + (a.forms_counted ?? 0), 0);
  // Unassigned agents first: they're the ones that need a station.
  const ordered = useMemo(
    () => [...agents].sort((a, b) => Number(!!a.assigned_station_id) - Number(!!b.assigned_station_id) || a.full_name.localeCompare(b.full_name)),
    [agents],
  );

  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="font-display text-2xl font-semibold">Aspirant overview</h1>
        {candidate && (
          <p className="text-sm font-medium text-primary">
            Vying for {candidatePosition ? positionLabel(candidatePosition.name) : "your race"}
            {candidate.party ? ` · ${candidate.party}` : ""}
          </p>
        )}
        <p className="text-sm text-muted-foreground">
          Where your results are in, where they're on their way, and where nobody is posted — by region, by campaign
          manager and by agent. For the live tally itself, see the{" "}
          <Link to="/dashboard" className="underline">
            public dashboard
          </Link>
          .
        </p>
      </div>

      <PendingApprovals />

      {isAspirant && <CoverageMapCard />}

      <CampaignManagerScorecard />

      <Card>
        <CardHeader>
          <CardTitle>Field agents</CardTitle>
          <CardDescription>
            {fullyCounted} of {assigned.length} assigned agents have every race counted · {formsCounted} of {formsExpected} forms
            in. Each race is tracked separately, and a station with several streams needs a form for every stream.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Agent</TableHead>
                <TableHead>Station</TableHead>
                <TableHead>Races</TableHead>
                <TableHead>Readiness</TableHead>
                <TableHead />
              </TableRow>
            </TableHeader>
            <TableBody>
              {ordered.map((a) => (
                <TableRow key={a.id}>
                  <TableCell>
                    <div className="font-medium">{a.full_name}</div>
                    <div className="text-xs text-muted-foreground">
                      {a.phone_number}
                      {a.campaign_manager_name ? ` · ${a.campaign_manager_name}` : ""}
                    </div>
                  </TableCell>
                  <TableCell className="text-muted-foreground">
                    {a.assigned_station_name ? (
                      <>
                        <div className="text-foreground">{a.assigned_station_name}</div>
                        <div className="text-xs">
                          {a.ward_name} · {a.constituency_name}
                          {(a.stream_count ?? 1) > 1 ? ` · ${a.stream_count} streams` : ""}
                        </div>
                      </>
                    ) : (
                      "Unassigned"
                    )}
                  </TableCell>
                  <TableCell>
                    <AgentCoverageBadges agent={a} />
                  </TableCell>
                  <TableCell>
                    <AgentReadiness agent={a} />
                  </TableCell>
                  <TableCell className="whitespace-nowrap text-right">
                    {isAspirant && (
                      <Button size="sm" variant="outline" onClick={() => setReassigning(a)}>
                        Reassign
                      </Button>
                    )}
                    <AgentActionButtons agent={a} onHistory={() => setHistoryFor(a)} />
                  </TableCell>
                </TableRow>
              ))}
              {agents.length === 0 && (
                <TableRow>
                  <TableCell colSpan={5} className="py-8 text-center text-muted-foreground">
                    No agents yet.
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Submissions</CardTitle>
          <CardDescription>{submissions.length} shown, most recent first</CardDescription>
        </CardHeader>
        <CardContent>
          <SubmissionsTable submissions={submissions} onSelect={setActiveId} />
        </CardContent>
      </Card>

      <SubmissionAuditPanel submissionId={activeId} onClose={() => setActiveId(null)} />
      <AssignmentDialog
        agent={reassigning}
        onClose={() => setReassigning(null)}
        onSaved={refresh}
        campaignManagers={campaignManagers.filter((cm) => cm.activated)}
      />
      <AssignmentHistoryDialog agent={historyFor} onClose={() => setHistoryFor(null)} />
    </div>
  );
}
