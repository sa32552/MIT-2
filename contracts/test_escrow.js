const { expect } = require("chai");
const { ethers } = require("hardhat");

describe("Escrow", function () {
  let escrow, usdc;
  let oracle, depositor, recipient, attacker;
  const AMOUNT = ethers.parseUnits("100", 6);

  async function signRelease(signer, lockId, recipientAddress) {
    const hash = ethers.solidityPackedKeccak256(["bytes32", "address"], [lockId, recipientAddress]);
    return signer.signMessage(ethers.getBytes(hash));
  }

  beforeEach(async () => {
    [oracle, depositor, recipient, attacker] = await ethers.getSigners();

    const ERC20Mock = await ethers.getContractFactory("ERC20Mock");
    usdc = await ERC20Mock.deploy("USD Coin", "USDC", 6);
    await usdc.mint(depositor.address, ethers.parseUnits("1000", 6));

    const Escrow = await ethers.getContractFactory("Escrow");
    escrow = await Escrow.deploy(await usdc.getAddress(), oracle.address);

    await usdc.connect(depositor).approve(await escrow.getAddress(), ethers.MaxUint256);
  });

  async function doLock() {
    const tx = await escrow.connect(depositor).lock(AMOUNT);
    const receipt = await tx.wait();
    return receipt.logs[1].args[0];
  }

  // ── lock() ────────────────────────────────────────────────────────────────

  describe("lock()", () => {
    it("transfère les USDC et émet Locked", async () => {
      await expect(escrow.connect(depositor).lock(AMOUNT))
        .to.emit(escrow, "Locked")
        .withArgs((_id) => true, depositor.address, AMOUNT);
      expect(await usdc.balanceOf(await escrow.getAddress())).to.equal(AMOUNT);
    });

    it("revert ZeroAmount", async () => {
      await expect(escrow.connect(depositor).lock(0)).to.be.revertedWithCustomError(escrow, "ZeroAmount");
    });

    it("revert si allowance insuffisante", async () => {
      await usdc.connect(depositor).approve(await escrow.getAddress(), 0);
      await expect(escrow.connect(depositor).lock(AMOUNT)).to.be.reverted;
    });
  });

  // ── release() ─────────────────────────────────────────────────────────────

  describe("release()", () => {
    it("libère les USDC avec signature oracle valide", async () => {
      const lockId = await doLock();
      const sig = await signRelease(oracle, lockId, recipient.address);
      await expect(escrow.release(lockId, recipient.address, sig))
        .to.emit(escrow, "Released")
        .withArgs(lockId, recipient.address, AMOUNT);
      expect(await usdc.balanceOf(recipient.address)).to.equal(AMOUNT);
    });

    it("revert InvalidSignature si mauvais signataire", async () => {
      const lockId = await doLock();
      const sig = await signRelease(attacker, lockId, recipient.address);
      await expect(escrow.release(lockId, recipient.address, sig))
        .to.be.revertedWithCustomError(escrow, "InvalidSignature");
    });

    it("revert InvalidSignature si mauvais recipient", async () => {
      const lockId = await doLock();
      const sig = await signRelease(oracle, lockId, recipient.address);
      await expect(escrow.release(lockId, attacker.address, sig))
        .to.be.revertedWithCustomError(escrow, "InvalidSignature");
    });

    it("revert LockNotFound", async () => {
      const fakeLockId = ethers.randomBytes(32);
      const sig = await signRelease(oracle, fakeLockId, recipient.address);
      await expect(escrow.release(fakeLockId, recipient.address, sig))
        .to.be.revertedWithCustomError(escrow, "LockNotFound");
    });

    it("revert AlreadyReleased sur double release", async () => {
      const lockId = await doLock();
      const sig = await signRelease(oracle, lockId, recipient.address);
      await escrow.release(lockId, recipient.address, sig);
      await expect(escrow.release(lockId, recipient.address, sig))
        .to.be.revertedWithCustomError(escrow, "AlreadyReleased");
    });
  });

  // ── refund() ──────────────────────────────────────────────────────────────

  describe("refund()", () => {
    it("rembourse le depositor et émet Refunded", async () => {
      const lockId = await doLock();
      await expect(escrow.connect(depositor).refund(lockId))
        .to.emit(escrow, "Refunded")
        .withArgs(lockId, depositor.address, AMOUNT);
      expect(await usdc.balanceOf(depositor.address)).to.equal(ethers.parseUnits("1000", 6));
    });

    it("revert NotDepositor si appelé par un tiers", async () => {
      const lockId = await doLock();
      await expect(escrow.connect(attacker).refund(lockId))
        .to.be.revertedWithCustomError(escrow, "NotDepositor");
    });

    it("revert AlreadyReleased si déjà libéré", async () => {
      const lockId = await doLock();
      const sig = await signRelease(oracle, lockId, recipient.address);
      await escrow.release(lockId, recipient.address, sig);
      await expect(escrow.connect(depositor).refund(lockId))
        .to.be.revertedWithCustomError(escrow, "AlreadyReleased");
    });
  });
});
