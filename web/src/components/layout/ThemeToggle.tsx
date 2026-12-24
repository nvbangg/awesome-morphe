import { Moon, Sun } from "lucide-react";
import { useTheme } from "next-themes";
import { flushSync } from "react-dom";

export function ThemeToggle() {
	const { resolvedTheme, setTheme } = useTheme();

	return (
		<button
			type="button"
			id="theme-toggle"
			onClick={() =>
				flushSync(() => setTheme(resolvedTheme === "dark" ? "light" : "dark"))
			}
			className="inline-flex items-center justify-center h-9 w-9 md:w-auto md:px-3 rounded-full font-semibold text-xs gap-1.5 transition-all bg-card hover:bg-divider text-foreground border border-divider cursor-pointer shrink-0 select-none active:scale-95"
		>
			<span className="sr-only">Toggle theme: </span>
			<Moon className="hidden dark:block size-4 text-secondary fill-secondary shrink-0" />
			<Sun className="dark:hidden size-4 text-warning fill-warning shrink-0" />
			<span className="hidden md:inline dark:md:hidden">Light</span>
			<span className="hidden dark:md:inline">Dark</span>
		</button>
	);
}
