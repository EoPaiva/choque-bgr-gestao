"use client";

import clsx from "clsx";
import {
  Activity,
  BookOpenCheck,
  BriefcaseBusiness,
  ChevronDown,
  ClipboardCheck,
  FileClock,
  Fingerprint,
  Gauge,
  GraduationCap,
  History,
  Inbox,
  LogOut,
  Menu,
  Radio,
  ScrollText,
  Settings,
  ShieldCheck,
  ShieldAlert,
  Siren,
  SlidersHorizontal,
  TicketCheck,
  Users,
  X,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { logout } from "@/app/login/actions";
import { can, type AccessContext } from "@/lib/access";

type NavigationItem = {
  href: string;
  label: string;
  icon: React.ComponentType<{ size?: number; strokeWidth?: number }>;
  permission?: string;
};

const groups: { label: string; items: NavigationItem[] }[] = [
  {
    label: "VISÃO GERAL",
    items: [{ href: "/dashboard", label: "Centro de Comando", icon: Gauge }],
  },
  {
    label: "OPERAÇÃO",
    items: [
      { href: "/readiness", label: "Prontidão", icon: Activity, permission: "operations.view" },
      { href: "/patrols", label: "Patrulhas", icon: Radio, permission: "patrol.view.all" },
      { href: "/shifts", label: "Controle de ponto", icon: FileClock, permission: "shift.view.all" },
    ],
  },
  {
    label: "EFETIVO",
    items: [
      { href: "/members", label: "Efetivo", icon: Users, permission: "member.view" },
      { href: "/recruitment", label: "Recrutamento", icon: ClipboardCheck, permission: "recruitment.view" },
      { href: "/recruits", label: "Recrutas", icon: ShieldCheck, permission: "recruitment.review" },
      { href: "/career", label: "Carreira", icon: BriefcaseBusiness, permission: "career.manage" },
      { href: "/qualifications", label: "Qualificações", icon: BookOpenCheck, permission: "qualification.view.all" },
      { href: "/trainings", label: "Treinamentos", icon: GraduationCap, permission: "training.view.self" },
    ],
  },
  {
    label: "ADMINISTRAÇÃO",
    items: [
      { href: "/inbox", label: "Caixa de entrada", icon: Inbox, permission: "admin.inbox.view" },
      { href: "/registration", label: "Portaria Digital", icon: ShieldCheck, permission: "registration.view" },
      { href: "/tickets", label: "Atendimentos", icon: TicketCheck, permission: "ticket.view" },
      { href: "/discipline", label: "Disciplina", icon: Siren, permission: "discipline.manage" },
    ],
  },
  {
    label: "INTELIGÊNCIA",
    items: [
      { href: "/changes", label: "O que mudou", icon: History, permission: "changes.view" },
      { href: "/reports", label: "Relatórios", icon: ClipboardCheck, permission: "reports.view" },
      { href: "/audit", label: "Auditoria", icon: ScrollText, permission: "decisions.view" },
      { href: "/identity", label: "Integridade", icon: Fingerprint, permission: "integrity.view" },
    ],
  },
  {
    label: "SISTEMA",
    items: [
      { href: "/settings", label: "Configurações", icon: Settings, permission: "settings.manage" },
      { href: "/maintenance", label: "Manutenção", icon: SlidersHorizontal, permission: "maintenance.manage" },
      { href: "/security", label: "Segurança", icon: ShieldAlert, permission: "security.manage" },
    ],
  },
];

function Sidebar({ context, close }: { context: AccessContext; close?: () => void }) {
  const pathname = usePathname();
  return (
    <>
      <div className="sidebar-brand">
        <div className="brand-mark small" aria-hidden="true">CB</div>
        <div><strong>CHOQUE BGR</strong><span>CENTRO DE COMANDO</span></div>
      </div>
      <nav className="sidebar-nav" aria-label="Navegação principal">
        {groups.map((group) => {
          const items = group.items.filter((item) => !item.permission || can(context, item.permission));
          if (!items.length) return null;
          return (
            <section className="nav-group" key={group.label}>
              <h2>{group.label}</h2>
              {items.map((item) => {
                const active = pathname === item.href || pathname.startsWith(`${item.href}/`);
                const Icon = item.icon;
                return (
                  <Link
                    aria-current={active ? "page" : undefined}
                    className={clsx("nav-item", active && "active")}
                    href={item.href}
                    key={item.href}
                    onClick={close}
                  >
                    <Icon size={16} strokeWidth={1.7} aria-hidden="true" />
                    <span>{item.label}</span>
                  </Link>
                );
              })}
            </section>
          );
        })}
      </nav>
      <div className="sidebar-clearance">
        <span>NÍVEL DE ACESSO</span><strong>{context.profile}</strong>
      </div>
    </>
  );
}

export function AppShell({ context, children }: { context: AccessContext; children: React.ReactNode }) {
  const [open, setOpen] = useState(false);
  const router = useRouter();
  useEffect(() => {
    const refresh = () => {
      if (document.visibilityState === "visible" && navigator.onLine) router.refresh();
    };
    const interval = window.setInterval(refresh, 30_000);
    window.addEventListener("online", refresh);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      window.clearInterval(interval);
      window.removeEventListener("online", refresh);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [router]);
  return (
    <div className="app-shell">
      <aside className="sidebar"><Sidebar context={context} /></aside>
      <div className={clsx("mobile-drawer", open && "open")} aria-hidden={!open}>
        <button className="drawer-close" onClick={() => setOpen(false)} aria-label="Fechar menu"><X /></button>
        <Sidebar context={context} close={() => setOpen(false)} />
      </div>
      {open && <button className="drawer-scrim" onClick={() => setOpen(false)} aria-label="Fechar menu" />}
      <div className="work-area">
        <header className="topbar">
          <button className="menu-trigger" onClick={() => setOpen(true)} aria-label="Abrir menu"><Menu /></button>
          <div className="system-state">
            <span><i className="state-dot operational" /> SISTEMA OPERACIONAL</span>
            <span><i className="state-dot operational" /> API CONECTADA</span>
          </div>
          <div className="member-control">
            <div><strong>{context.member.mta_nick}</strong><span>{context.member.rank_name ?? "Sem patente"}</span></div>
            <ChevronDown className="member-chevron" size={15} aria-hidden="true" />
            <form action={logout}>
              <button className="account-exit" type="submit" aria-label="Sair do Centro de Comando"><LogOut size={15} aria-hidden="true" /></button>
            </form>
          </div>
        </header>
        <main className="command-content">{children}</main>
      </div>
    </div>
  );
}
