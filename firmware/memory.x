/* Application slot of the XIAO nRF52840 Sense S140 v7 bootloader layout. */
MEMORY
{
  FLASH : ORIGIN = 0x27000, LENGTH = 0xED000 - 0x27000
  RAM   : ORIGIN = 0x20006000, LENGTH = 0x20040000 - 0x20006000
}
