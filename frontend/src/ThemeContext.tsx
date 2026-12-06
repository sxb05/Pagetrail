import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { Monitor, Moon, Sun } from "lucide-react";
import GlideSelect from "./components/GlideSelect";

export type ThemePreference = "light" | "dark" | "system";

type ThemeContextValue = {
  preference: ThemePreference;
  setPreference: (preference: ThemePreference) => void;
};

const STORAGE_KEY = "pagetrail-theme";
const ThemeContext = createContext<ThemeContextValue | null>(null);

function isThemePreference(value: string | null): value is ThemePreference {
  return value === "light" || value === "dark" || value === "system";
}

function readPreference(): ThemePreference {
  try {
    const stored = window.localStorage.getItem(STORAGE_KEY);
    return isThemePreference(stored) ? stored : "system";
  } catch (error) {
    console.warn("Unable to read the saved theme preference.", error);
    return "system";
  }
}

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [preference, setPreference] = useState<ThemePreference>(readPreference);

  useEffect(() => {
    const systemPreference = window.matchMedia("(prefers-color-scheme: dark)");
    const applyTheme = () => {
      const theme =
        preference === "system"
          ? systemPreference.matches
            ? "dark"
            : "light"
          : preference;
      const root = document.documentElement;
      root.dataset.theme = theme;
      root.style.colorScheme = theme;

      const themeColor = document.querySelector<HTMLMetaElement>(
        'meta[name="theme-color"]',
      );
      themeColor?.setAttribute(
        "content",
        theme === "dark" ? "#11110f" : "#eeece6",
      );
    };

    applyTheme();
    try {
      window.localStorage.setItem(STORAGE_KEY, preference);
    } catch (error) {
      console.warn("Unable to save the theme preference.", error);
    }

    if (preference === "system") {
      systemPreference.addEventListener("change", applyTheme);
      return () => systemPreference.removeEventListener("change", applyTheme);
    }
  }, [preference]);

  const value = useMemo(
    () => ({ preference, setPreference }),
    [preference],
  );

  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}

export function useTheme(): ThemeContextValue {
  const context = useContext(ThemeContext);
  if (!context) {
    throw new Error("useTheme must be used within a ThemeProvider.");
  }
  return context;
}

export function ThemeSelector() {
  const { preference, setPreference } = useTheme();
  const Icon = preference === "system" ? Monitor : preference === "light" ? Sun : Moon;

  return (
    <div className="theme-selector">
      <Icon size={15} aria-hidden="true" />
      <GlideSelect
        ariaLabel="Color theme"
        value={preference}
        options={[
          { value: "system", label: "System" },
          { value: "light", label: "Light" },
          { value: "dark", label: "Dark" },
        ]}
        onChange={(value) => {
          if (isThemePreference(value)) setPreference(value);
        }}
        size="sm"
        menuWidth={130}
      />
    </div>
  );
}
