import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { Toaster } from "sonner";
import { App } from "@/App";
import { reloadForUpdate } from "@/components/layout/ErrorPage";
import { startStoredLanguage } from "@/i18n";
import { TooltipProvider } from "@/components/ui/menus";
import { ApiError } from "@/lib/api";
import { persister, tidyKept } from "@/lib/persist";
import { ThemeProvider, useTheme } from "@/lib/theme";
import "@/index.css";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      // Realtime events refetch what changed, so cached data is shown at once and fetched again only after a while.
      // A page left for five minutes lets its data go (a tab open for hours held everything it had ever shown);
      // reopened, it shows what the browser kept (lib/persist.ts) while it asks again.
      staleTime: 2 * 60_000,
      gcTime: 5 * 60_000,
      refetchOnWindowFocus: false,
      retry: (count, error) => !(error instanceof ApiError && error.status < 500) && count < 2,
      // kept in the browser between visits (lib/persist.ts): reopening shows the last data while it refreshes
      persister: persister.persisterFn,
    },
  },
});

function ThemedToaster() {
  const { resolved } = useTheme();
  return <Toaster theme={resolved} position="bottom-right" richColors closeButton toastOptions={{ className: "font-sans" }} />;
}

startStoredLanguage();
tidyKept();

// A file a page needs is gone (Mastarr was updated while the tab was open): load the new version instead of failing
window.addEventListener("vite:preloadError", (event) => {
  if (reloadForUpdate()) event.preventDefault();
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ThemeProvider>
      <QueryClientProvider client={queryClient}>
        <TooltipProvider delayDuration={250}>
          <App />
          <ThemedToaster />
        </TooltipProvider>
      </QueryClientProvider>
    </ThemeProvider>
  </StrictMode>,
);
