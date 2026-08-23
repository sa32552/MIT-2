const { expect } = require("chai");
const { ethers } = require("hardhat");

describe("USDCVault", function () {
  let vault, usdc;
  let oracle, depositor, recipient, attacker;
  const AMOUNT = ethers.parseUnits("100", 6); // 100 USDC (6 decimals)

  async function signRelease(signer, lockId, recipientAddress) {
    const messageHash = ethers.solidityPackedKeccak256(
      ["bytes32", "address"],
      [lockId, recipientAddress]
    );
    return signer.signMessage(ethers.getBytes(messageHash));
  }

  beforeEach(async () => {
    [oracle, depositor, recipient, attacker] = await ethers.getSigners();

    // Déploiement d'un token ERC20 mock (USDC)
    const ERC20Mock = await ethers.getContractFactory("ERC20Mock");
    usdc = await ERC20Mock.deploy("USD Coin", "USDC", 6);

    // Mint 1000 USDC au depositor
    await usdc.mint(depositor.address, ethers.parseUnits("1000", 6));

    // Déploiement du vault
    const Vault = await ethers.getContractFactory("USDCVault");
    vault = await Vault.deploy(await usdc.getAddress(), oracle.address);

    // Approve du vault par le depositor
    await usdc.connect(depositor).approve(await vault.getAddress(), ethers.MaxUint256);
  });

  // ─── lock() ───────────────────────────────────────────────────────────────

  describe("lock()", () => {
    it("transfère les USDC vers le vault et émet Locked", async () => {
      await expect(vault.connect(depositor).lock(AMOUNT))
        .to.emit(vault, "Locked")
        .withArgs((_lockId) => true, depositor.address, AMOUNT);

      expect(await usdc.balanceOf(await vault.getAddress())).to.equal(AMOUNT);
    });

    it("revert si amount == 0", async () => {
      await expect(vault.connect(depositor).lock(0)).to.be.revertedWithCustomError(vault, "ZeroAmount");
    });

    it("revert si allowance insuffisante", async () => {
      await usdc.connect(depositor).approve(await vault.getAddress(), 0);
      await expect(vault.connect(depositor).lock(AMOUNT)).to.be.reverted;
    });
  });

  // ─── release() ────────────────────────────────────────────────────────────

  describe("release()", () => {
    let lockId;

    beforeEach(async () => {
      const tx = await vault.connect(depositor).lock(AMOUNT);
      const receipt = await tx.wait();
      lockId = receipt.logs[1].args[0]; // event Locked, 1er arg = lockId
    });

    it("libère les USDC vers le recipient avec une signature oracle valide", async () => {
      const sig = await signRelease(oracle, lockId, recipient.address);

      await expect(vault.release(lockId, recipient.address, sig))
        .to.emit(vault, "Released")
        .withArgs(lockId, recipient.address, AMOUNT);

      expect(await usdc.balanceOf(recipient.address)).to.equal(AMOUNT);
      expect(await usdc.balanceOf(await vault.getAddress())).to.equal(0);
    });

    it("revert si la signature est invalide (mauvais signataire)", async () => {
      const sig = await signRelease(attacker, lockId, recipient.address);
      await expect(vault.release(lockId, recipient.address, sig))
        .to.be.revertedWithCustomError(vault, "InvalidSignature");
    });

    it("revert si le recipient ne correspond pas à la signature", async () => {
      const sig = await signRelease(oracle, lockId, recipient.address);
      await expect(vault.release(lockId, attacker.address, sig))
        .to.be.revertedWithCustomError(vault, "InvalidSignature");
    });

    it("revert si le lockId est inconnu", async () => {
      const fakeLockId = ethers.randomBytes(32);
      const sig = await signRelease(oracle, fakeLockId, recipient.address);
      await expect(vault.release(fakeLockId, recipient.address, sig))
        .to.be.revertedWithCustomError(vault, "LockNotFound");
    });

    it("revert si déjà libéré (double release)", async () => {
      const sig = await signRelease(oracle, lockId, recipient.address);
      await vault.release(lockId, recipient.address, sig);

      const sig2 = await signRelease(oracle, lockId, recipient.address);
      await expect(vault.release(lockId, recipient.address, sig2))
        .to.be.revertedWithCustomError(vault, "AlreadyReleased");
    });

    it("marque le lock comme released après libération", async () => {
      const sig = await signRelease(oracle, lockId, recipient.address);
      await vault.release(lockId, recipient.address, sig);

      const l = await vault.locks(lockId);
      expect(l.released).to.be.true;
    });
  });
});
