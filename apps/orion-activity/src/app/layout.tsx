import '../index.css';

export const metadata = {
  title: 'OrionXn Cinema & Watch SDK — Discord Activity',
  description: 'OrionXn Cinema & Watch SDK - Discord Activity',
};

export default function RootLayout({ children }) {
  return (
    <html lang="es" className="dark">
      <head>
        <meta
          name="viewport"
          content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no"
        />
        <link rel="preconnect" href="https://fonts.googleapis.com" />
        <link
          rel="preconnect"
          href="https://fonts.gstatic.com"
          crossOrigin="anonymous"
        />
        <link
          href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@300;400;500;600;700;800&family=JetBrains+Mono:wght@400;500;700&display=swap"
          rel="stylesheet"
        />
        <link rel="icon" type="image/png" href="/orion-eye.png" />
      </head>
      <body>{children}</body>
    </html>
  );
}
