import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";

import "./index.css";
import { AdminPage } from "@/pages/AdminPage";
import { HostPage } from "@/pages/HostPage";
import { HostPickerPage } from "@/pages/HostPickerPage";
import { JoinPage } from "@/pages/JoinPage";
import { PlayPage } from "@/pages/PlayPage";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      // Live state arrives over the socket, so REST reads exist for cold loads and the host
      // console. Retrying them aggressively would just add noise.
      retry: 1,
      refetchOnWindowFocus: false,
      staleTime: 5_000,
    },
  },
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Routes>
          <Route path="/" element={<JoinPage />} />
          {/* A shareable player link: the code is prefilled, so they only type a name. */}
          <Route path="/join/:code" element={<JoinPage />} />
          {/* The session code lives in the URL, so a play link is shareable and a reload
              lands back in the same session (docs/11 §1). */}
          <Route path="/play/:code" element={<PlayPage />} />
          <Route path="/play" element={<PlayPage />} />
          <Route path="/host" element={<HostPickerPage />} />
          <Route path="/host/:code" element={<HostPage />} />
          <Route path="/admin" element={<AdminPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);
