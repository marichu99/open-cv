import { useCampaignManagerScores } from "@/lib/hooks";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Badge } from "@/components/ui/badge";
import { Progress } from "@/components/ui/progress";
import { AgentActionButtons } from "@/components/campaign/AgentTools";
import { formatPct, timeAgo } from "@/lib/utils";
import type { AgentWithAssignment, CampaignManagerScore } from "@/types";

function Ratio({ n, of }: { n: number; of: number }) {
  return (
    <span className="font-mono tabular-nums">
      {n}
      <span className="text-muted-foreground">/{of}</span>
    </span>
  );
}

/** One row per campaign manager: how many agents they recruited and
 * placed, how ready those agents are, how many forms have come in, and
 * how clean those forms were. The aspirant manages campaign managers, not
 * agents — this is the view for that. */
export function CampaignManagerScorecard() {
  const { data: rows } = useCampaignManagerScores();

  return (
    <Card>
      <CardHeader>
        <CardTitle>Campaign managers</CardTitle>
        <CardDescription>
          Recruitment, readiness, delivery and form quality for each campaign manager's team. Flag rate counts uploads that
          were refused, superseded or counted with warnings.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Campaign manager</TableHead>
              <TableHead>Agents placed</TableHead>
              <TableHead>Practised</TableHead>
              <TableHead>Checked in</TableHead>
              <TableHead className="min-w-36">Forms counted</TableHead>
              <TableHead>Flag rate</TableHead>
              <TableHead>After close</TableHead>
              <TableHead />
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((r: CampaignManagerScore) => {
              const formsPct = r.forms_expected ? (r.forms_counted / r.forms_expected) * 100 : 0;
              return (
                <TableRow key={r.id}>
                  <TableCell>
                    <div className="font-medium">{r.full_name}</div>
                    <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
                      {r.activated ? `seen ${timeAgo(r.last_seen_at)}` : <Badge variant="warning">Awaiting approval</Badge>}
                    </div>
                  </TableCell>
                  <TableCell>
                    <Ratio n={r.agents_assigned} of={r.agents_total} />
                    <div className="text-xs text-muted-foreground">{r.stations_covered} stations</div>
                  </TableCell>
                  <TableCell>
                    <Ratio n={r.agents_practiced} of={r.agents_total} />
                  </TableCell>
                  <TableCell>
                    <Ratio n={r.agents_checked_in} of={r.agents_assigned} />
                  </TableCell>
                  <TableCell>
                    <div className="flex flex-col gap-1">
                      <Ratio n={r.forms_counted} of={r.forms_expected} />
                      <Progress value={formsPct} />
                    </div>
                  </TableCell>
                  <TableCell>
                    {r.flag_rate === null ? (
                      <span className="text-muted-foreground">—</span>
                    ) : (
                      <Badge variant={r.flag_rate >= 25 ? "destructive" : r.flag_rate >= 10 ? "warning" : "success"}>
                        {formatPct(r.flag_rate)}
                      </Badge>
                    )}
                    <div className="text-xs text-muted-foreground">{r.submissions} uploads</div>
                  </TableCell>
                  <TableCell className="text-muted-foreground">
                    {r.median_minutes_after_close === null ? "—" : `${r.median_minutes_after_close} min`}
                  </TableCell>
                  <TableCell className="text-right">
                    <AgentActionButtons agent={{ id: r.id, full_name: r.full_name } as AgentWithAssignment} />
                  </TableCell>
                </TableRow>
              );
            })}
            {rows.length === 0 && (
              <TableRow>
                <TableCell colSpan={8} className="py-8 text-center text-muted-foreground">
                  No campaign managers have registered under you yet.
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
        <p className="mt-3 text-xs text-muted-foreground">
          "After close" is the median time from polls closing to a counted upload — shown once the election-day times
          are configured.
        </p>
      </CardContent>
    </Card>
  );
}
