import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, Bell, Copy, UserPlus, XCircle } from "lucide-react";
import { toast } from "sonner";
import { api, getToken } from "@/lib/api";
import { getSocket } from "@/lib/socket";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { cn, timeAgo } from "@/lib/utils";
import type { AppNotification } from "@/types";

const ICON: Record<AppNotification["kind"], { icon: typeof Bell; tone: string }> = {
  submission_flagged: { icon: AlertTriangle, tone: "text-warning" },
  submission_rejected: { icon: XCircle, tone: "text-destructive" },
  submission_duplicate: { icon: Copy, tone: "text-muted-foreground" },
  campaign_manager_pending: { icon: UserPlus, tone: "text-primary" },
};

/** In-app alerts for aspirants and campaign managers: a stored feed (so
 * nothing's missed while the page was closed) that also updates live —
 * the socket joins this account's private room with its token, and each
 * new alert arrives as a toast too. */
export function NotificationBell() {
  const [items, setItems] = useState<AppNotification[]>([]);
  const [unread, setUnread] = useState(0);

  const load = useCallback(() => {
    api
      .get<{ unread: number; items: AppNotification[] }>("/api/notifications")
      .then((res) => {
        setItems(res.data.items);
        setUnread(res.data.unread);
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    load();
    const socket = getSocket();
    const join = () => socket.emit("authenticate", { token: getToken() });
    const onNotification = (n: AppNotification) => {
      setItems((prev) => [n, ...prev.filter((p) => p.id !== n.id)]);
      setUnread((u) => u + 1);
      (n.kind === "submission_rejected" ? toast.error : toast.warning)(n.title, { description: n.body ?? undefined });
    };
    join();
    socket.on("connect", join); // rooms don't survive a reconnect
    socket.on("notification", onNotification);
    const poll = setInterval(load, 60000);
    return () => {
      socket.off("connect", join);
      socket.off("notification", onNotification);
      clearInterval(poll);
    };
  }, [load]);

  function markAllRead() {
    api.post("/api/notifications/read", {}).then(() => {
      setUnread(0);
      setItems((prev) => prev.map((n) => ({ ...n, read: true })));
    });
  }

  return (
    <Popover onOpenChange={(open) => !open && unread > 0 && markAllRead()}>
      <PopoverTrigger asChild>
        <button
          type="button"
          aria-label={unread ? `${unread} unread notifications` : "Notifications"}
          className="relative rounded-full border border-border bg-card p-2 text-muted-foreground shadow-sm hover:text-foreground"
        >
          <Bell className="size-4" />
          {unread > 0 && (
            <span className="absolute -right-1 -top-1 flex min-w-4 items-center justify-center rounded-full bg-destructive px-1 text-[10px] font-semibold text-destructive-foreground">
              {unread > 99 ? "99+" : unread}
            </span>
          )}
        </button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-96 p-0">
        <div className="flex items-center justify-between border-b border-border px-3 py-2">
          <span className="text-sm font-medium">Notifications</span>
          {unread > 0 && (
            <button type="button" onClick={markAllRead} className="text-xs text-primary hover:underline">
              Mark all read
            </button>
          )}
        </div>
        <ul className="max-h-96 divide-y divide-border overflow-y-auto">
          {items.length === 0 && <li className="px-3 py-8 text-center text-sm text-muted-foreground">Nothing yet.</li>}
          {items.map((n) => {
            const { icon: Icon, tone } = ICON[n.kind] ?? ICON.submission_flagged;
            return (
              <li key={n.id} className={cn("flex gap-2.5 px-3 py-2.5", !n.read && "bg-accent/40")}>
                <Icon className={cn("mt-0.5 size-4 shrink-0", tone)} />
                <div className="min-w-0 flex-1">
                  <div className="text-sm font-medium">{n.title}</div>
                  {n.body && <div className="text-xs text-muted-foreground">{n.body}</div>}
                  <div className="mt-0.5 text-[11px] text-muted-foreground">{timeAgo(n.created_at)}</div>
                </div>
              </li>
            );
          })}
        </ul>
      </PopoverContent>
    </Popover>
  );
}
