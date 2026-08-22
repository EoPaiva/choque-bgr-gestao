import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import ProjectStatusPage from "./page";

describe("project status page", () => {
  it("shows the production exception without hiding the security debt", () => {
    render(<ProjectStatusPage />);

    expect(screen.getByText("20 / 22")).toBeInTheDocument();
    expect(screen.getByText("EXCEÇÃO")).toBeInTheDocument();
    expect(screen.getByText("PRODUÇÃO ONLINE")).toBeInTheDocument();
    expect(screen.getByText("Rotação de credenciais e permissões mínimas")).toBeInTheDocument();
  });
});
