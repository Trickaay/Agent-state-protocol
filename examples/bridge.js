(() => {
  const BRIDGE_URL = "http://127.0.0.1:8765";
  let lastCmdId = 0;

  function clickButtonByText(label) {
    const btn = [...document.querySelectorAll("button")].find(
      (b) => b.textContent.trim().toLowerCase() === label.toLowerCase()
    );
    if (btn) btn.click();
  }

  function pressKey(key, code) {
    window.dispatchEvent(new KeyboardEvent("keydown", { key, code, bubbles: true }));
    setTimeout(() => {
      window.dispatchEvent(new KeyboardEvent("keyup", { key, code, bubbles: true }));
    }, 150);
  }

  function executeCommand(cmd) {
    const { action, args = {} } = cmd;
    console.log("[ASP Bridge] Executing:", action, args);

    if (action === "select_world" && args.world) {
      clickButtonByText(args.world);
    } else if (action === "mode_transition") {
      if (args.state === "free_flight") clickButtonByText("Free flight");
      if (args.state === "low_pass_surface") clickButtonByText("Descend");
      if (args.state === "orbital_sandbox") pressKey("Escape", "Escape");
    } else if (action === "aim_at_target") {
      pressKey("t", "KeyT");
    } else if (action === "travel_to_target") {
      clickButtonByText("Travel");
    } else if (action === "match_velocity") {
      pressKey("m", "KeyM");
    } else if (action === "apply_thrust") {
      // Maps direction ("ahead", "back", "left", "right", "up", "down") to WASD/RF
      const keyMap = { ahead: "KeyW", back: "KeyS", left: "KeyA", right: "KeyD", up: "KeyR", down: "KeyF" };
      const code = keyMap[args.direction || "ahead"];
      if (code) pressKey(code.replace("Key", "").toLowerCase(), code);
    } else if (action === "set_solar_mass" && args.multiplier !== undefined) {
      // Hooks into Gravity lab slider if open, or dispatches custom event for sim.js
      window.dispatchEvent(new CustomEvent("asp:set_solar_mass", { detail: args }));
    }
  }

  // Poll ASP runtime for queued commands every 250ms
  setInterval(async () => {
    try {
      const res = await fetch(`${BRIDGE_URL}/commands?after=${lastCmdId}`);
      const commands = await res.json();
      for (const cmd of commands) {
        lastCmdId = Math.max(lastCmdId, cmd.id);
        executeCommand(cmd);
      }
    } catch (_) {}
  }, 250);

  // Stream telemetry snapshot back to ASP runtime every 1s
  setInterval(async () => {
    try {
      const hudText = document.body.innerText.slice(0, 600);
      await fetch(`${BRIDGE_URL}/telemetry`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          url: window.location.href,
          visible_hud_excerpt: hudText.replace(/\s+/g, " ").trim()
        })
      });
    } catch (_) {}
  }, 1000);
})();
