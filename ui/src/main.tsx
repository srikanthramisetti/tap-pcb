import '@fontsource/chakra-petch/600.css'
import '@fontsource/ibm-plex-mono/400.css'
import '@fontsource/ibm-plex-mono/500.css'
import '@fontsource/ibm-plex-sans/400.css'
import '@fontsource/ibm-plex-sans/500.css'
import 'uplot/dist/uPlot.min.css'
import { createRoot } from 'react-dom/client'
import App from './App'
import './tokens.css'

createRoot(document.getElementById('root')!).render(<App />)
