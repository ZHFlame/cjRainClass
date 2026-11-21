import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { RichText } from "./RichText";

describe("RichText", () => {
  it("renders formatted HTML without executing scripts", () => {
    const { container } = render(
      <RichText html={'<p>题干 <strong>BGP</strong></p><script>window.__xss = true</script>'} />,
    );
    expect(container).toHaveTextContent("题干 BGP");
    expect(container.querySelector("strong")).toBeInTheDocument();
    expect(container.querySelector("script")).toBeNull();
    expect((window as unknown as { __xss?: boolean }).__xss).toBeUndefined();
  });

  it("proxies images and exposes the original URL on click", () => {
    const onClick = vi.fn();
    render(
      <RichText
        html={'<p><img src="https://qn-sc0.yuketang.cn/a.png" /></p>'}
        imageProxy={(url) => `/proxy?url=${encodeURIComponent(url)}`}
        onImageClick={onClick}
      />,
    );
    const img = screen.getByAltText("题图");
    expect(img.getAttribute("src")).toContain("/proxy?url=");
    img.closest("button")?.click();
    expect(onClick).toHaveBeenCalledWith("https://qn-sc0.yuketang.cn/a.png");
  });

  it("renders plain text with newlines preserved", () => {
    const { container } = render(<RichText html={"第一行\n第二行"} />);
    expect(container.textContent).toContain("第一行\n第二行");
    expect(container.querySelector(".rich-text")).toBeInTheDocument();
  });
});
