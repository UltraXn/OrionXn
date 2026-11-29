'use client';

import dynamic from 'next/dynamic';

const VoiceApp = dynamic(() => import('../App'), { ssr: false });

export default function Page() {
  return <VoiceApp />;
}
