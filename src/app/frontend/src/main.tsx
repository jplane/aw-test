import { createRoot } from 'react-dom/client';
import { AppRoot } from './AppRoot';
import './style.css';

const rootElement = document.getElementById('root');
if (!rootElement) throw new Error('Missing application root');
const root = createRoot(rootElement);
root.render(<AppRoot config={{ ...import.meta.env, ...window.__APP_CONFIG__ }} />);
