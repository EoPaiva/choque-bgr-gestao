import { Check, X } from "lucide-react";
import { notFound } from "next/navigation";

import { DataTable, MetricStrip, PageHeader, SectionHeader, Status } from "@/components/ui";
import { commandCenterFetch } from "@/lib/api";
import { dateTime, duration, label } from "@/lib/format";

import { changeRank } from "../../actions";

type Row = Record<string, unknown>;
type MemberData = {
  dossier: {
    member: Row;
    valid_hours_ms: number;
    patrol_statistics: Record<string, unknown>;
    personnel_actions: Row[];
    punishments: Row[];
    absences: Row[];
    qualifications: Row[];
    flags: Row[];
  };
  eligibility: {
    checks: Record<string, boolean>;
    next_rank: Row | null;
    rank_days: number;
    valid_hours_ms: number;
    missing_courses: string[];
    eligible_for_human_review: boolean;
  };
};

export default async function MemberPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  if (!/^\d+$/.test(id)) notFound();
  const data = await commandCenterFetch<MemberData>(`/v1/members/${id}`);
  const member = data.dossier.member;
  const stats = data.dossier.patrol_statistics;
  return <>
    <PageHeader code={`DOS / ${String(member.character_id ?? "—")}`} title={`${String(member.rank_name ?? "SEM PATENTE")} / ${String(member.mta_nick)}`} description="Dossiê funcional consolidado. Dados sensíveis sujeitos a RBAC e auditoria." />
    <MetricStrip items={[
      { label: "SITUAÇÃO", value: <Status value={member.status} /> },
      { label: "HORAS VÁLIDAS", value: duration(data.dossier.valid_hours_ms) },
      { label: "PATRULHAS", value: String(stats.total ?? 0) },
      { label: "TEMPO NA PATENTE", value: `${data.eligibility.rank_days} dias` },
    ]} />
    <div className="dossier-layout">
      <div className="dossier-main">
        <section className="command-section dossier-section"><SectionHeader index="01" title="Identificação" />
          <dl className="document-grid">
            <div><dt>Discord ID</dt><dd><code>{String(member.discord_id)}</code></dd></div>
            <div><dt>ID MTA</dt><dd>{String(member.character_id ?? "—")}</dd></div>
            <div><dt>Unidade</dt><dd>{String(member.unit ?? "—")}</dd></div>
            <div><dt>Ingresso</dt><dd>{dateTime(Number(member.joined_at))}</dd></div>
            <div><dt>Sincronização</dt><dd><Status value={member.rank_sync_status} /></dd></div>
            <div><dt>Última atividade</dt><dd>{dateTime(Number(member.last_activity_at))}</dd></div>
          </dl>
        </section>
        <section className="command-section dossier-section"><SectionHeader index="02" title="Carreira" />
          <div className="timeline">{data.dossier.personnel_actions.length ? data.dossier.personnel_actions.map((row) => <div key={String(row.id)}><time>{dateTime(Number(row.created_at))}</time><span /><div><strong>{label(row.action_type)}</strong><p>{String(row.reason ?? "Sem observação")}</p></div></div>) : <p className="muted">Nenhuma movimentação registrada.</p>}</div>
        </section>
        <section className="command-section dossier-section"><SectionHeader index="03" title="Qualificações" />
          <DataTable rows={data.dossier.qualifications} columns={[
            { key: "course_name", label: "CURSO", render: (row) => <strong>{String(row.course_name)}</strong> },
            { key: "result", label: "RESULTADO", render: (row) => <Status value={row.result} /> },
            { key: "recorded_at", label: "REGISTRO", render: (row) => dateTime(Number(row.recorded_at)) },
          ]} />
        </section>
        <section className="command-section dossier-section"><SectionHeader index="04" title="Disciplina e integridade" />
          <DataTable rows={[...data.dossier.punishments, ...data.dossier.flags]} columns={[
            { key: "id", label: "REGISTRO", render: (row) => <code>#{String(row.id)}</code> },
            { key: "punishment_type", label: "TIPO", render: (row) => label(row.punishment_type ?? row.flag_type) },
            { key: "status", label: "STATUS", render: (row) => <Status value={row.status} /> },
            { key: "reason", label: "MOTIVO" },
          ]} />
        </section>
      </div>
      <aside className="eligibility-panel">
        <span className="technical-index">CAR / ANÁLISE</span><h2>Elegibilidade</h2>
        <Status value={data.eligibility.eligible_for_human_review ? "ELIGIBLE" : "REVIEW_REQUIRED"} />
        <div className="checklist">{Object.entries(data.eligibility.checks).map(([key, passed]) => <div key={key}>{passed ? <Check size={15} /> : <X size={15} />}<span>{label(key)}</span><strong>{passed ? "ATENDIDO" : "PENDENTE"}</strong></div>)}</div>
        {data.eligibility.next_rank && <form action={changeRank} className="decision-form">
          <h3>Propor movimentação</h3>
          <div className="rank-transition"><span>{String(member.rank_name ?? "Sem patente")}</span><strong>→</strong><span>{String(data.eligibility.next_rank.name)}</span></div>
          <input type="hidden" name="discordId" value={id} /><input type="hidden" name="targetRankId" value={String(data.eligibility.next_rank.id)} /><input type="hidden" name="action" value="PROMOTION" />
          <label>Motivo<textarea name="reason" required minLength={3} /></label>
          <label>Confirmação<input name="confirmation" required pattern="CONFIRMAR" placeholder="Digite CONFIRMAR" /></label>
          <button className="button button-primary" type="submit" disabled={!data.eligibility.eligible_for_human_review}>Registrar e sincronizar</button>
          <p>A promoção nunca é automática. O Discord será atualizado pelo outbox.</p>
        </form>}
      </aside>
    </div>
  </>;
}

