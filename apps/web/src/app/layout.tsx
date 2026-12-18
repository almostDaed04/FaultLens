import type { Metadata } from 'next';
import '@fontsource-variable/inter';
import '@fontsource/jetbrains-mono/400.css';
import './globals.css';
import './lab.css';
import { Providers } from '@/components/providers';
import { Shell } from '@/components/shell';
export const metadata:Metadata={title:{default:'FaultLens — Incident intelligence',template:'%s · FaultLens'},description:'An evidence-first workspace for autonomous incident investigation and verified patch review.',robots:{index:false,follow:false}};
export default function RootLayout({children}:{children:React.ReactNode}){return <html lang="en"><body><Providers><Shell>{children}</Shell></Providers></body></html>;}
