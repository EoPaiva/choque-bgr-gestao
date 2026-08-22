import Link from "next/link";

export default function AccessDeniedPage() {
  return (
    <main className="standalone-state">
      <span className="technical-index">AUT / 403</span>
      <h1>Acesso não autorizado</h1>
      <p>A conta Discord foi reconhecida, mas não corresponde a um membro autorizado.</p>
      <Link className="button button-secondary" href="/login">Voltar à identificação</Link>
    </main>
  );
}

