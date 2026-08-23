const { ethers } = require("hardhat");

async function main() {
  const [deployer] = await ethers.getSigners();
  console.log("Deploying with:", deployer.address);

  const usdcAddress  = process.env.USDC_ADDRESS  || "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"; // USDC mainnet
  const oracleAddress = process.env.ORACLE_ADDRESS || deployer.address;

  const Escrow = await ethers.getContractFactory("Escrow");
  const escrow = await Escrow.deploy(usdcAddress, oracleAddress);
  await escrow.waitForDeployment();

  console.log("Escrow deployed at:", await escrow.getAddress());
}

main().catch((err) => { console.error(err); process.exit(1); });
