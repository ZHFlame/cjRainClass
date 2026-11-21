import { MoonIcon, SunIcon } from "./Icons";
import { useTheme } from "../lib/theme";

export function ThemeToggle() {
  const { resolved, toggle } = useTheme();
  return (
    <button
      className="icon-btn theme-toggle"
      onClick={toggle}
      title={resolved === "dark" ? "切换到浅色模式" : "切换到深色模式"}
      aria-label={resolved === "dark" ? "切换到浅色模式" : "切换到深色模式"}
    >
      {resolved === "dark" ? <SunIcon size={18} /> : <MoonIcon size={18} />}
    </button>
  );
}
