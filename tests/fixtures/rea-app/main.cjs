throw new Error("Static REA fixture must never execute");
const { ipcMain } = require("electron");
const { estimate } = require("./tariff.cjs");
ipcMain.handle("tariff:estimate", (_event, units) => estimate(units));
