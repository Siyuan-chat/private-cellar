import { defineConfig } from "vite";
import { readFileSync } from "node:fs";
export default defineConfig({
  build: {
    outDir: "../cellar/web",
    emptyOutDir: true,
    modulePreload: false,
    rollupOptions: {
      output: { entryFileNames: "app.js", assetFileNames: "app[extname]" },
    },
  },
  plugins: [
    {
      name: "license-notices",
      generateBundle() {
        const source = ["react", "react-dom", "scheduler"]
          .map(
            (name) =>
              name +
              "\n" +
              readFileSync("node_modules/" + name + "/LICENSE", "utf8"),
          )
          .join("\n");
        this.emitFile({ type: "asset", fileName: "LICENSE.txt", source });
      },
    },
  ],
});
