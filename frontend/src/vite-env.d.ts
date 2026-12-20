/// <reference types="vite/client" />

interface DownloadDonePayload {
  filename: string;
  savePath: string;
}

interface Window {
  notraDesktop?: {
    isMac: boolean;
    notify: (title: string, body: string) => void;
    revealFile?: (savePath: string) => void;
    onDownloadDone?: (cb: (payload: DownloadDonePayload) => void) => () => void;
  };
}
