import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import App from './App.tsx';
import { createQueryClient } from './lib/queryClient';
import { registerServiceWorker } from './lib/push';
import { watchAlertTaps } from './lib/openAlert';
import './index.css';

registerServiceWorker();
watchAlertTaps();

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App queryClient={createQueryClient()} />
  </StrictMode>,
);
