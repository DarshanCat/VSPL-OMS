"use client";
import React, { useState, useEffect, useRef, useLayoutEffect } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import {
  LayoutDashboard,
  Boxes,
  ArrowRightLeft,
  Route,
  Layers,
  History,
  PackageCheck,
  Truck,
  FilePlus,
  FileSpreadsheet,
  AlertTriangle,
  FileText,
  Bot,
  ShieldAlert,
  ShieldCheck,
  Sun,
  Moon,
  Menu,
  X,
  LogOut,
  Bell,
  Search,
  ChevronRight,
  Factory,
  Sparkles,
  CheckSquare,
  Users as UsersIcon,
  Building2,
  CalendarClock,
  GanttChartSquare,
  CalendarRange,
  Inbox,
  GitMerge,
  Cog,
  Clock,
  UserCircle,
  AlertOctagon,
  Link2,
  ClipboardCheck,
  GraduationCap,
  Eye,
  CalendarCheck,
  TrendingUp,
  Warehouse,
  ClipboardList,
  PencilLine,
  BarChart3,
  Wallet,
} from "lucide-react";
import { logout, getCurrentUserRole, getCurrentUserRoles, getCurrentUser, getPlanningConfig } from "@/lib/api";
import { resolveWorkspace } from "@/lib/workspaces";

// STORE is a physical material-handling role: it must see only the navigation it is
// actually authorized to use (Move Parts, and Rejection Tracking for melting-entry
// execution), never the planning/quality/dispatch/admin surfaces those roles govern.
// Every other existing role's navigation is left exactly as it was -- this allowlist
// only ever narrows what STORE specifically sees.
const STORE_ALLOWED_HREFS = new Set([
  "/dashboard",
  "/production/move",
  "/production/tracking",
  "/production/history",
  "/quality/nc",
  "/training/work-instructions",
]);

// DATA_ANALYST is a dedicated view-only / analytics role: "he can view but cant move and create anything".
// They have visibility into dashboards, live WIP matrix, tracking timelines, stock inventory, and reports,
// while all operational creation, material movement, machining entry, and master data editing actions are hidden.
const DATA_ANALYST_DISALLOWED_HREFS = new Set([
  "/production/entry",             // Cannot enter production
  "/production/move",              // Cannot move material
  "/orders/intake",                // Cannot create OAR orders
  "/planning/wo-generation",       // Cannot generate WOs
  "/orders/po-matching",           // Cannot edit PO matches
  "/planning/wo-release",          // Cannot release WOs
  "/planning/conversion",          // Cannot execute conversions
  "/continuous-casting/inward",    // Cannot inward raw bars
  "/continuous-casting/stores",    // Cannot execute stores transactions
  "/continuous-casting/cutting",   // Cannot execute saw cutting
  "/packing",                      // Cannot edit packing queue
  "/dispatch",                     // Cannot execute dispatch
  "/admin/users",                  // Cannot manage users
]);

interface NavItem {
  name: string;
  href: string;
  icon: React.ReactNode;
  badge?: string;
  roles?: string[];
  exactRoles?: boolean; // true: the CEO-as-admin shortcut does not apply (Admin/listed roles only)
  superAdminOnly?: boolean; // true: shown only to a super admin (is_super_admin on the user)
}

interface NavGroup {
  group: string;
  items: NavItem[];
  /** Hidden unless setup planning is switched on (GET /api/v1/planning/config). */
  requires?: "planning";
}

const NAV_GROUPS: NavGroup[] = [
  {
    group: "OVERVIEW",
    items: [
      {
        name: "Dashboard",
        href: "/dashboard",
        icon: <LayoutDashboard className="h-4 w-4" />,
      },
      {
        name: "AI Copilot",
        href: "/ai",
        icon: <Bot className="h-4 w-4 text-purple-500" />,
        badge: "AI Live",
      },
    ],
  },
  {
    group: "PRODUCTION & WIP",
    items: [
      {
        name: "My Work Queue",
        href: "/my-work",
        icon: <ClipboardList className="h-4 w-4 text-blue-500" />,
      },
      {
        name: "Production Entry",
        href: "/production/entry",
        icon: <CheckSquare className="h-4 w-4 text-emerald-500" />,
        badge: "Entry",
      },
      {
        name: "Move Parts (Shop Floor)",
        href: "/production/move",
        icon: <ArrowRightLeft className="h-4 w-4 text-blue-500" />,
        badge: "Floor",
      },
      {
        name: "Vendor Tracking",
        href: "/production/vendor",
        icon: <Truck className="h-4 w-4 text-purple-500" />,
        badge: "Vendor",
      },
      {
        name: "MRB Review Board",
        href: "/quality/mrb",
        icon: <ClipboardCheck className="h-4 w-4 text-amber-500" />,
        badge: "MRB",
        roles: ["admin", "qa", "planner", "ceo"],
      },
      {
        name: "Part Tracker",
        href: "/tracking/part",
        icon: <Search className="h-4 w-4 text-sky-600" />,
        badge: "Where is it?",
        roles: ["admin", "ceo", "planner", "sales", "production_manager", "f1_manager", "f2_manager", "f3_manager", "sp_manager", "fi_manager", "packing_manager", "dispatch_manager"],
      },
      {
        name: "WO Tracking & Timeline",
        href: "/production/tracking",
        icon: <Route className="h-4 w-4 text-purple-500" />,
      },
      {
        name: "Live WIP Matrix",
        href: "/production/wip",
        icon: <Layers className="h-4 w-4 text-amber-500" />,
      },
      {
        name: "Movement History",
        href: "/production/history",
        icon: <History className="h-4 w-4" />,
      },
    ],
  },
  {
    group: "PACKING & DISPATCH",
    items: [
      {
        name: "Stage 6: Packing Queue",
        href: "/packing",
        icon: <PackageCheck className="h-4 w-4 text-cyan-500" />,
      },
      {
        name: "Stage 7: BSR (Bonded Store)",
        href: "/bsr",
        icon: <Warehouse className="h-4 w-4 text-purple-500" />,
      },
      {
        name: "Stage 8: Dispatch Center",
        href: "/dispatch",
        icon: <Truck className="h-4 w-4 text-emerald-500" />,
      },
    ],
  },
  {
    group: "PLANNING & SCHEDULING",
    requires: "planning",
    items: [
      {
        name: "Setups",
        href: "/planning/setups",
        icon: <CalendarRange className="h-4 w-4 text-orange-500" />,
        roles: ["admin", "planner"],
      },
      {
        name: "Customer Schedule",
        href: "/planning/customer-schedule",
        icon: <CalendarRange className="h-4 w-4 text-orange-500" />,
        roles: ["admin", "planner"],
      },
      {
        name: "Planning Table",
        href: "/planning/planning-table",
        icon: <GanttChartSquare className="h-4 w-4 text-orange-500" />,
        roles: ["admin", "planner"],
      },
      {
        name: "Delay Board",
        href: "/planning/delays",
        icon: <AlertTriangle className="h-4 w-4 text-rose-500" />,
        roles: ["admin", "planner"],
      },
      {
        name: "Unassigned",
        href: "/planning/unassigned",
        icon: <Inbox className="h-4 w-4 text-zinc-500" />,
        roles: ["admin", "planner"],
      },
    ],
  },
  {
    group: "MASTERS",
    items: [
      {
        name: "Customer Master",
        href: "/masters/customers",
        icon: <Building2 className="h-4 w-4 text-blue-500" />,
        roles: ["admin", "planner", "sales", "ceo", "engineering"],
      },
      {
        name: "Part Master",
        href: "/masters/parts",
        icon: <Layers className="h-4 w-4 text-indigo-500" />,
      },
      {
        name: "PO Master",
        href: "/masters/pos",
        icon: <FileSpreadsheet className="h-4 w-4 text-emerald-500" />,
        roles: ["admin", "planner", "sales", "ceo"],
      },
      {
        name: "Schedule Master",
        href: "/masters/schedules",
        icon: <CalendarClock className="h-4 w-4 text-amber-500" />,
        roles: ["admin", "planner", "sales", "ceo"],
      },
      {
        name: "Machine Master",
        href: "/masters/machines",
        icon: <Cog className="h-4 w-4 text-indigo-500" />,
      },
      {
        name: "Shift Master",
        href: "/masters/shifts",
        icon: <Clock className="h-4 w-4 text-indigo-500" />,
      },
      {
        name: "Operator Master",
        href: "/masters/operators",
        icon: <UserCircle className="h-4 w-4 text-indigo-500" />,
      },
      {
        name: "Rejection Type Master",
        href: "/masters/rejection-types",
        icon: <AlertOctagon className="h-4 w-4 text-indigo-500" />,
      },
    ],
  },
  {
    group: "OPERATIONS & PLANNING",
    items: [
      {
        name: "Order Intake (OAR)",
        href: "/orders/intake",
        icon: <FilePlus className="h-4 w-4" />,
        roles: ["admin", "planner", "sales", "ceo"],
      },
      {
        name: "Generate Work Orders",
        href: "/planning/wo-generation",
        icon: <Layers className="h-4 w-4 text-emerald-500" />,
        roles: ["admin", "planner", "sales", "ceo", "engineering"],
      },
      {
        name: "OAR & WO List",
        href: "/orders/list",
        icon: <FileSpreadsheet className="h-4 w-4 text-blue-500" />,
      },
      {
        name: "PO Matching",
        href: "/orders/po-matching",
        icon: <GitMerge className="h-4 w-4 text-indigo-500" />,
        roles: ["admin", "planner", "sales", "ceo"],
      },
      {
        name: "WO Release & Routing",
        href: "/planning/wo-release",
        icon: <Factory className="h-4 w-4" />,
      },
      {
        name: "WO Release Search",
        href: "/planning/wo-release-search",
        icon: <Search className="h-4 w-4 text-sky-500" />,
        badge: "Search",
      },
      {
        name: "Routing Master",
        href: "/planning/routing-master",
        icon: <Route className="h-4 w-4 text-indigo-500" />,
        roles: ["admin", "planner", "ceo", "engineering", "production_manager", "sales"],
        badge: "New",
      },
      {
        name: "Edit Work Order",
        href: "/planning/wo-edit",
        icon: <PencilLine className="h-4 w-4 text-blue-500" />,
        roles: ["admin", "planner"],
      },
      {
        name: "Rejection Stock",
        href: "/rejection-stock",
        icon: <AlertOctagon className="h-4 w-4 text-rose-500" />,
        roles: ["admin", "planner", "ceo"],
        badge: "New",
      },
      {
        name: "Conversion Material",
        href: "/conversion-material",
        icon: <Boxes className="h-4 w-4 text-indigo-500" />,
        roles: ["admin", "planner", "ceo"],
        badge: "New",
      },
      {
        name: "Rejection Tracking",
        href: "/quality/nc",
        icon: <AlertTriangle className="h-4 w-4 text-rose-500" />,
      },
    ],
  },
  {
    group: "SALES & ACCOUNTS",
    items: [
      {
        name: "PO → Dispatch → Collection",
        href: "/sales/po-cycle",
        icon: <BarChart3 className="h-4 w-4 text-emerald-500" />,
        roles: ["admin", "ceo", "sales", "accounts", "planner", "scm"],
      },
      {
        name: "Tax Invoices",
        href: "/accounts/invoices",
        icon: <Wallet className="h-4 w-4 text-emerald-500" />,
        roles: ["admin", "accounts", "sales", "dispatch", "scm", "ceo", "planner"],
      },
      {
        name: "Invoices & Payments",
        href: "/accounts/payments",
        icon: <Wallet className="h-4 w-4 text-indigo-500" />,
        roles: ["admin", "accounts", "scm"],
      },
    ],
  },
  {
    group: "CONTINUOUS CASTING",
    items: [
      { name: "Materials", href: "/continuous-casting/materials", icon: <Layers className="h-4 w-4 text-amber-600" /> },
      { name: "Inward & QA", href: "/continuous-casting/inward", icon: <PackageCheck className="h-4 w-4 text-amber-600" /> },
      { name: "Stock", href: "/continuous-casting/stock", icon: <Boxes className="h-4 w-4 text-amber-600" /> },
      { name: "Planning", href: "/continuous-casting/planning", icon: <CalendarClock className="h-4 w-4 text-amber-600" /> },
      { name: "Stores Transactions", href: "/continuous-casting/stores", icon: <ArrowRightLeft className="h-4 w-4 text-amber-600" /> },
      { name: "Cutting", href: "/continuous-casting/cutting", icon: <Cog className="h-4 w-4 text-amber-600" /> },
      { name: "Traceability", href: "/continuous-casting/traceability", icon: <GitMerge className="h-4 w-4 text-amber-600" /> },
    ],
  },
  {
    group: "INTELLIGENCE & REPORTS",
    items: [
      {
        name: "OMS Engine Batch",
        href: "/oms",
        icon: <FileSpreadsheet className="h-4 w-4 text-emerald-600" />,
      },
      {
        name: "Sales-Ops Daily Report",
        href: "/reports/sales-ops",
        icon: <TrendingUp className="h-4 w-4 text-indigo-500" />,
        badge: "Standup",
      },
      {
        name: "Data Editor (Super Admin)",
        href: "/admin/data-editor",
        icon: <ShieldCheck className="h-4 w-4 text-indigo-500" />,
        roles: ["admin"],
        exactRoles: true,
        superAdminOnly: true,
      },
      {
        name: "Daily Rejection Value",
        href: "/reports/rejections",
        icon: <AlertTriangle className="h-4 w-4 text-rose-500" />,
        roles: ["admin", "accounts"],
        exactRoles: true,
      },
      {
        name: "Manufacturing Reports",
        href: "/reports",
        icon: <FileText className="h-4 w-4" />,
      },
    ],
  },
  {
    group: "HELP & TRAINING",
    items: [
      {
        name: "Work Instructions Guide",
        href: "/training/work-instructions",
        icon: <GraduationCap className="h-4 w-4 text-cyan-500" />,
        badge: "Interactive",
      },
    ],
  },
  {
    group: "ADMINISTRATION",
    items: [
      {
        name: "Users",
        href: "/admin/users",
        icon: <UsersIcon className="h-4 w-4 text-zinc-500" />,
        roles: ["admin"],
      },
      {
        name: "Activity Log",
        href: "/admin/activity",
        icon: <History className="h-4 w-4 text-zinc-500" />,
        roles: ["admin"],
      },
      {
        name: "Roles & Responsibilities",
        href: "/roles",
        icon: <ShieldAlert className="h-4 w-4 text-zinc-500" />,
      },
    ],
  },
];

// Persist sidebar scroll position across page transitions and re-renders
let globalSidebarScrollTop = 0;
const useIsomorphicLayoutEffect = typeof window !== "undefined" ? useLayoutEffect : useEffect;

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [darkMode, setDarkMode] = useState(false);
  const [userRole, setUserRole] = useState<string | null>(null);
  const [userRoles, setUserRoles] = useState<string[]>([]);
  const [isSuperAdmin, setIsSuperAdmin] = useState(false);
  const [planningEnabled, setPlanningEnabled] = useState(false);
  const [currentUser, setCurrentUser] = useState<{ full_name: string; email: string } | null>(null);
  const [notificationCount, setNotificationCount] = useState(3);
  const [showNotifications, setShowNotifications] = useState(false);
  const navScrollRef = useRef<HTMLDivElement>(null);

  // Track user scroll position in sidebar in real time
  const handleNavScroll = (e: React.UIEvent<HTMLDivElement>) => {
    const top = e.currentTarget.scrollTop;
    globalSidebarScrollTop = top;
    try {
      sessionStorage.setItem("smes_sidebar_scroll", String(top));
    } catch {}
  };

  // Synchronously restore sidebar scroll position before browser paint on route changes
  useIsomorphicLayoutEffect(() => {
    const navEl = navScrollRef.current;
    if (!navEl) return;

    let targetTop = globalSidebarScrollTop;
    try {
      const saved = sessionStorage.getItem("smes_sidebar_scroll");
      if (saved !== null) {
        targetTop = Number(saved);
      }
    } catch {}

    if (targetTop > 0) {
      navEl.scrollTop = targetTop;
    }

    // Auto-scroll the active menu item into view if it was outside the visible viewport
    const frameId = requestAnimationFrame(() => {
      if (!navEl) return;
      const activeEl = navEl.querySelector<HTMLElement>('[data-active="true"]');
      if (activeEl) {
        const containerRect = navEl.getBoundingClientRect();
        const activeRect = activeEl.getBoundingClientRect();
        if (activeRect.top < containerRect.top || activeRect.bottom > containerRect.bottom) {
          activeEl.scrollIntoView({ block: "nearest", behavior: "auto" });
        }
      }
    });

    return () => cancelAnimationFrame(frameId);
  }, [pathname]);

  useEffect(() => {
    const role = getCurrentUserRole();
    const roles = getCurrentUserRoles();
    setUserRole(role);
    setUserRoles(roles);
    if (role === "data_analyst" && DATA_ANALYST_DISALLOWED_HREFS.has(pathname)) {
      router.replace("/dashboard");
      return;
    }
    getCurrentUser()
      .then((u) => {
        setCurrentUser({ full_name: u.full_name, email: u.email });
        setIsSuperAdmin(!!u.is_super_admin);
        if (u.roles && Array.isArray(u.roles)) {
          setUserRoles(u.roles);
        }
        // A password-change-pending account must set a permanent password before
        // reaching any other page -- the backend re-asserts this at every login too
        // (must_change_password is re-checked, not a one-time client flag).
        if (u.must_change_password && pathname !== "/change-password") {
          router.replace("/change-password");
        }
      })
      .catch(() => setCurrentUser(null));
  }, [pathname, router]);

  // Setup planning: fetched once; the Planning & Scheduling menu only shows when it is switched on.
  useEffect(() => {
    getPlanningConfig()
      .then((c) => setPlanningEnabled(!!c?.setup_planning_enabled))
      .catch(() => setPlanningEnabled(false));
  }, []);

  const workspace = resolveWorkspace(userRoles.length ? userRoles : [userRole]);
  const visibleNavGroups = NAV_GROUPS
    .filter((grp) => grp.requires !== "planning" || planningEnabled)
    .map((grp) => ({
      ...grp,
      items: grp.items.filter((item) => {
        if (userRoles.includes("store") && !userRoles.some((r) => r !== "store") && !STORE_ALLOWED_HREFS.has(item.href)) return false;
        if (userRole === "data_analyst" && DATA_ANALYST_DISALLOWED_HREFS.has(item.href)) return false;
        // CEO has full Admin access, so any Admin item is a CEO item too.
        if (item.superAdminOnly && !isSuperAdmin) return false;
        if (item.roles && !item.roles.some((r) => userRoles.includes(r) || (!item.exactRoles && r === "admin" && userRoles.includes("ceo")))) return false;
        // New stage roles / Accounts get a focused menu; existing roles are unchanged.
        if (workspace && !workspace.hrefs.includes(item.href) && !(workspace.groups || []).includes(grp.group)) return false;
        return true;
      }),
    }))
    .filter((grp) => grp.items.length > 0);

  useEffect(() => {
    // Detect system dark mode or stored preference
    if (localStorage.getItem("theme") === "dark" || (!("theme" in localStorage) && window.matchMedia("(prefers-color-scheme: dark)").matches)) {
      setDarkMode(true);
      document.documentElement.classList.add("dark");
    } else {
      setDarkMode(false);
      document.documentElement.classList.remove("dark");
    }
  }, []);

  const toggleDarkMode = () => {
    if (darkMode) {
      document.documentElement.classList.remove("dark");
      localStorage.setItem("theme", "light");
      setDarkMode(false);
    } else {
      document.documentElement.classList.add("dark");
      localStorage.setItem("theme", "dark");
      setDarkMode(true);
    }
  };

  return (
    <div className="flex min-h-screen bg-zinc-50 dark:bg-zinc-950 text-zinc-900 dark:text-zinc-100 font-sans antialiased">
      {/* Mobile backdrop */}
      {sidebarOpen && (
        <div
          className="fixed inset-0 z-40 bg-black/60 backdrop-blur-sm lg:hidden"
          onClick={() => setSidebarOpen(false)}
        />
      )}

      {/* Sidebar */}
      <aside
        className={`fixed inset-y-0 left-0 z-50 flex w-72 flex-col border-r border-zinc-200 dark:border-zinc-800/80 bg-white dark:bg-zinc-900/95 backdrop-blur transition-transform duration-300 ease-in-out lg:translate-x-0 ${
          sidebarOpen ? "translate-x-0" : "-translate-x-full"
        }`}
      >
        {/* Brand Header */}
        <div className="flex h-16 items-center justify-between border-b border-zinc-200 dark:border-zinc-800 px-6">
          <Link href="/dashboard" className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-gradient-to-br from-blue-600 to-indigo-700 text-white shadow-md shadow-blue-500/20 font-bold text-lg">
              V
            </div>
            <div>
              <span className="font-bold text-base tracking-tight text-zinc-900 dark:text-zinc-100">
                VSPL <span className="text-blue-600 dark:text-blue-400">SMES</span>
              </span>
              <p className="text-[10px] font-medium tracking-wider text-zinc-400 uppercase">
                Smart Execution System
              </p>
            </div>
          </Link>
          <button
            onClick={() => setSidebarOpen(false)}
            className="rounded-lg p-1 text-zinc-400 hover:bg-zinc-100 hover:text-zinc-700 dark:hover:bg-zinc-800 lg:hidden"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        {/* Quick Action Floor Badge (not for SCM, whose menu has no Move Parts) */}
        {workspace?.key !== "SCM" && (
        <div className="p-4 border-b border-zinc-100 dark:border-zinc-800/50">
          <Link
            href="/production/move"
            className="flex items-center justify-between rounded-xl bg-gradient-to-r from-blue-600 to-indigo-600 p-3 text-white shadow-sm hover:opacity-95 transition-opacity"
          >
            <div className="flex items-center gap-2.5">
              <ArrowRightLeft className="h-4 w-4" />
              <span className="text-xs font-semibold">Move Parts on Floor</span>
            </div>
            <span className="rounded-md bg-white/20 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider">
              Scan
            </span>
          </Link>
        </div>
        )}

        {/* Navigation Items */}
        <div
          ref={navScrollRef}
          onScroll={handleNavScroll}
          className="flex-1 overflow-y-auto px-4 py-4 space-y-6"
        >
          {visibleNavGroups.map((grp) => (
            <div key={grp.group}>
              <h4 className="px-3 text-[10px] font-bold tracking-wider text-zinc-400 uppercase">
                {grp.group}
              </h4>
              <div className="mt-1.5 space-y-0.5">
                {grp.items.map((item) => {
                  const isActive = pathname === item.href || pathname.startsWith(item.href + "/");
                  return (
                    <Link
                      key={item.href}
                      href={item.href}
                      data-active={isActive ? "true" : "false"}
                      onClick={() => {
                        if (navScrollRef.current) {
                          const top = navScrollRef.current.scrollTop;
                          globalSidebarScrollTop = top;
                          try {
                            sessionStorage.setItem("smes_sidebar_scroll", String(top));
                          } catch {}
                        }
                        setSidebarOpen(false);
                      }}
                      className={`flex items-center justify-between rounded-lg px-3 py-2 text-xs font-medium transition-all ${
                        isActive
                          ? "bg-blue-50 text-blue-600 dark:bg-blue-950/50 dark:text-blue-400 font-semibold shadow-xs"
                          : "text-zinc-600 hover:bg-zinc-100 hover:text-zinc-900 dark:text-zinc-400 dark:hover:bg-zinc-800 dark:hover:text-zinc-200"
                      }`}
                    >
                      <div className="flex items-center gap-3">
                        {item.icon}
                        <span>{item.name}</span>
                      </div>
                      {item.badge && (
                        <span className="rounded-md bg-purple-500/10 text-purple-600 dark:text-purple-400 px-1.5 py-0.5 text-[9px] font-bold uppercase">
                          {item.badge}
                        </span>
                      )}
                    </Link>
                  );
                })}
              </div>
            </div>
          ))}
        </div>

        {/* Footer / User Role Switcher */}
        <div className="border-t border-zinc-200 dark:border-zinc-800 p-4">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2.5 overflow-hidden">
              <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-blue-100 dark:bg-blue-900 text-blue-700 dark:text-blue-300 font-bold text-xs">
                {currentUser
                  ? currentUser.full_name
                      .split(/\s+/)
                      .filter(Boolean)
                      .slice(0, 2)
                      .map((part) => part[0]?.toUpperCase())
                      .join("") || "?"
                  : "?"}
              </div>
              <div className="overflow-hidden">
                <div className="flex items-center gap-1.5">
                  <p className="truncate text-xs font-bold text-zinc-900 dark:text-zinc-100">
                    {currentUser ? currentUser.full_name : "..."}
                  </p>
                  {userRole === "data_analyst" && (
                    <span className="shrink-0 rounded bg-cyan-100 dark:bg-cyan-950/80 px-1.5 py-0.2 text-[9px] font-extrabold text-cyan-700 dark:text-cyan-300 border border-cyan-500/30">
                      View Only
                    </span>
                  )}
                </div>
                <p className="truncate text-[10px] text-zinc-500 dark:text-zinc-400">
                  {currentUser ? currentUser.email : ""}
                </p>
              </div>
            </div>
            <button
              onClick={logout}
              title="Logout"
              className="rounded-lg p-1.5 text-zinc-400 hover:bg-zinc-100 hover:text-zinc-700 dark:hover:bg-zinc-800 dark:hover:text-zinc-200 transition-colors"
            >
              <LogOut className="h-4 w-4" />
            </button>
          </div>
        </div>
      </aside>

      {/* Main Content Area */}
      <div className="flex flex-1 flex-col lg:pl-72 min-w-0 max-w-full">
        {/* Top Navbar */}
        <header className="sticky top-0 z-30 flex h-16 items-center justify-between border-b border-zinc-200 dark:border-zinc-800 bg-white/80 dark:bg-zinc-900/80 px-6 backdrop-blur">
          <div className="flex items-center gap-4">
            <button
              onClick={() => setSidebarOpen(true)}
              className="rounded-lg p-2 text-zinc-500 hover:bg-zinc-100 hover:text-zinc-700 dark:hover:bg-zinc-800 lg:hidden"
            >
              <Menu className="h-5 w-5" />
            </button>
            <div className="flex items-center gap-2 text-xs font-medium text-zinc-500">
              <Factory className="h-4 w-4 text-blue-600" />
              <span>Plant 1 (Foundry & CNC)</span>
              <span className="text-zinc-300 dark:text-zinc-700">•</span>
              <span className="rounded-full bg-emerald-500/10 text-emerald-600 px-2 py-0.5 text-[10px] font-bold">
                OMS Engine v3.3
              </span>
            </div>
          </div>

          {/* Top Actions */}
          <div className="flex items-center gap-3">
            {/* View-Only Indicator for DATA_ANALYST */}
            {userRole === "data_analyst" && (
              <div
                className="hidden sm:flex items-center gap-1.5 rounded-full bg-cyan-50 dark:bg-cyan-950/60 border border-cyan-500/40 px-3 py-1 text-[11px] font-bold text-cyan-700 dark:text-cyan-300 shadow-sm"
                title="View-Only Access: Viewing dashboards, live WIP matrix, and reports is enabled. Creation and movement actions are restricted."
              >
                <Eye className="h-3.5 w-3.5 text-cyan-600 dark:text-cyan-400" />
                <span>VIEW-ONLY ACCESS (DATA ANALYST)</span>
              </div>
            )}

            {/* AI Assistant Button */}
            <Link
              href="/ai"
              className="hidden sm:flex items-center gap-2 rounded-lg border border-purple-500/30 bg-purple-500/10 px-3 py-1.5 text-xs font-semibold text-purple-600 dark:text-purple-400 hover:bg-purple-500/20 transition-colors"
            >
              <Sparkles className="h-3.5 w-3.5" />
              <span>Ask AI Intelligence</span>
            </Link>

            {/* Dark Mode Toggle */}
            <button
              onClick={toggleDarkMode}
              className="rounded-lg p-2 text-zinc-500 hover:bg-zinc-100 hover:text-zinc-700 dark:hover:bg-zinc-800 dark:hover:text-zinc-200 transition-colors"
              title="Toggle theme"
            >
              {darkMode ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </button>

            {/* Notification Badge */}
            <div className="relative">
              <button
                onClick={() => setShowNotifications(!showNotifications)}
                className="relative rounded-lg p-2 text-zinc-500 hover:bg-zinc-100 hover:text-zinc-700 dark:hover:bg-zinc-800 dark:hover:text-zinc-200 transition-colors"
              >
                <Bell className="h-4 w-4" />
                {notificationCount > 0 && (
                  <span className="absolute top-1.5 right-1.5 flex h-2 w-2 rounded-full bg-rose-500 ring-2 ring-white dark:ring-zinc-900" />
                )}
              </button>

              {/* Proactive Notification Dropdown */}
              {showNotifications && (
                <div className="absolute right-0 mt-2 w-80 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 p-4 shadow-xl z-50">
                  <div className="flex items-center justify-between border-b border-zinc-100 dark:border-zinc-800 pb-2">
                    <h5 className="text-xs font-bold text-zinc-900 dark:text-zinc-100">Live AI Insights</h5>
                    <span className="text-[10px] text-zinc-400">3 Alerts</span>
                  </div>
                  <div className="mt-3 space-y-2.5">
                    <div className="rounded-lg bg-rose-50 dark:bg-rose-950/40 p-2.5 border border-rose-200 dark:border-rose-900/50">
                      <p className="text-xs font-bold text-rose-700 dark:text-rose-400">WO-1005 Overdue</p>
                      <p className="text-[11px] text-rose-600 dark:text-rose-300">2 days overdue at FI stage for HAL Aerospace.</p>
                    </div>
                    <div className="rounded-lg bg-amber-50 dark:bg-amber-950/40 p-2.5 border border-amber-200 dark:border-amber-900/50">
                      <p className="text-xs font-bold text-amber-700 dark:text-amber-400">F2 Machining Buffer High</p>
                      <p className="text-[11px] text-amber-600 dark:text-amber-300">480 pieces waiting at CNC Lathe 01.</p>
                    </div>
                    <div className="rounded-lg bg-blue-50 dark:bg-blue-950/40 p-2.5 border border-blue-200 dark:border-blue-900/50">
                      <p className="text-xs font-bold text-blue-700 dark:text-blue-400">Packing Queue Update</p>
                      <p className="text-[11px] text-blue-600 dark:text-blue-300">200 pieces ready for dispatch in bay.</p>
                    </div>
                  </div>
                </div>
              )}
            </div>
          </div>
        </header>

        {/* Dynamic Page Content */}
        <main className="flex-1 p-4 sm:p-6 lg:p-8 max-w-7xl w-full mx-auto min-w-0">{children}</main>
      </div>
    </div>
  );
}
