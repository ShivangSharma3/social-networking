const { validate } = require("./environment.cjs");
const targets = require("./targets.json");

validate(process.env, targets);

module.exports = { turbopack: { root: __dirname } };
