export async function connectAccount(config, onChange) {
  if (!config.firebase) return null;
  const [firebase, sdk] = await Promise.all([
    import("https://www.gstatic.com/firebasejs/11.10.0/firebase-app.js"),
    import("https://www.gstatic.com/firebasejs/11.10.0/firebase-auth.js"),
  ]);
  const auth = sdk.getAuth(firebase.initializeApp(config.firebase));
  auth.languageCode = "en";
  if (config.auth_emulator) {
    sdk.connectAuthEmulator(auth, config.auth_emulator, { disableWarnings: true });
  }
  await sdk.setPersistence(auth, sdk.browserSessionPersistence);
  sdk.onAuthStateChanged(auth, onChange);
  return {
    google: () => sdk.signInWithPopup(auth, new sdk.GoogleAuthProvider()),
    email: (email, password) => sdk.signInWithEmailAndPassword(auth, email, password),
    create: (email, password) => sdk.createUserWithEmailAndPassword(auth, email, password),
    logout: () => sdk.signOut(auth),
  };
}
