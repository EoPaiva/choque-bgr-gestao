import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import ProjectStatusPage from "./page";

describe("project status page", () => {
  it("shows completed work without declaring the public gate open", () => {
    render(<ProjectStatusPage />);

    expect(screen.getByText("20 / 22")).toBeInTheDocument();
    expect(screen.getByText("RETIDO")).toBeInTheDocument();
    expect(screen.getByText("Rotação de credenciais e permissões mínimas")).toBeInTheDocument();
  });
});
