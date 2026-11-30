import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { OrbApp } from './OrbApp';
import './orb.css';

createRoot(document.getElementById('orb-root')!).render(
  <StrictMode>
    <OrbApp />
  </StrictMode>,
);
