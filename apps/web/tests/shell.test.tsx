import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import HomePage from "../src/app/page";

describe("Trip club fixture shell", () => {
  it("labels itself as a fixture-only shell and renders no fake navigation links", () => {
    const { container } = render(<HomePage />);

    expect(screen.getByTestId("fixture-shell-banner")).toHaveTextContent(
      /Trip club · Fixture-only shell/i,
    );
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(
      "A little time in Porto.",
    );
    expect(container.querySelectorAll("nav")).toHaveLength(0);
    expect(container.querySelectorAll("a[href]")).toHaveLength(0);
    expect(container.querySelectorAll("button")).toHaveLength(0);
    expect(container.textContent).not.toMatch(/\bT\d{2}\b/);
  });
});
